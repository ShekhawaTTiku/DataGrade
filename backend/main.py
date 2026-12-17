from __future__ import annotations

import hashlib
import json
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, HTTPException, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session

from backend.cleaning import CleaningError, clean_dataframe, export_cleaned
from backend.config import BASE_DIR, get_settings
from backend.database import Blueprint, Dataset, QualityRun, get_db, init_db
from backend.llm_service import generate_blueprint
from backend.profiler import ProfileError, profile_dataframe, profile_file
from backend.schemas import (
    ApprovedConfiguration,
    BlueprintResponse,
    CleaningAction,
    CleaningRequest,
    ColumnDiagnostic,
    ColumnProfile,
    ContextQuestionnaire,
    DatasetUploadResponse,
    DimensionResult,
    HealthResponse,
    QualityReportResponse,
    ScoreRequest,
    SelectSheetRequest,
    SheetInfo,
    SuggestedRules,
)
from backend.scoring import SCORING_VERSION, classify_health_status, load_dataset_for_scoring, run_deterministic_scoring


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize SQLite tables and upload folder on startup."""
    get_settings().get_upload_dir()
    init_db()
    yield


app = FastAPI(
    title="DataGrade",
    version="1.0.1",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health", response_model=HealthResponse)
def health_check() -> HealthResponse:
    """Return backend health and boolean provider configuration status."""
    settings = get_settings()
    return HealthResponse(
        status="ok",
        gemini_configured=settings.is_gemini_configured(),
        gemini_model=settings.GEMINI_MODEL,
        groq_configured=settings.is_groq_configured(),
        groq_model=settings.GROQ_MODEL,
    )


def _extract_profile_snapshot(profile: dict) -> dict:
    return {
        "filename": profile["filename"],
        "sheet_name": profile["sheet_name"],
        "selected_sheet": profile["selected_sheet"],
        "available_sheets": profile["available_sheets"],
        "warnings": profile["warnings"],
        "row_count": profile["row_count"],
        "col_count": profile["col_count"],
        "overall_null_percentage": profile["overall_null_percentage"],
        "columns": profile["columns"],
    }


def _build_upload_response(dataset_id: str, filename: str, profile: dict) -> DatasetUploadResponse:
    return DatasetUploadResponse(
        dataset_id=dataset_id,
        filename=filename,
        sheet_name=profile["selected_sheet"],
        selected_sheet=profile["selected_sheet"],
        available_sheets=[SheetInfo.model_validate(s) for s in profile["available_sheets"]],
        warnings=profile["warnings"],
        row_count=profile["row_count"],
        col_count=profile["col_count"],
        overall_null_percentage=profile["overall_null_percentage"],
        columns=[ColumnProfile.model_validate(c) for c in profile["columns"]],
        preview_rows=profile["preview_rows"],
    )


@app.post("/api/datasets/upload", response_model=DatasetUploadResponse)
def upload_dataset(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> DatasetUploadResponse:
    """Upload a .csv or .xlsx file, profile it locally, and persist metadata."""
    settings = get_settings()
    filename = Path(file.filename or "upload").name
    ext = Path(filename).suffix.lower()
    if ext not in {".csv", ".xlsx"}:
        raise HTTPException(
            status_code=400,
            detail="Unsupported file format. Please upload a .csv or .xlsx file.",
        )

    dataset_id = str(uuid.uuid4())
    upload_dir = settings.get_upload_dir()
    dest_path = upload_dir / f"{dataset_id}{ext}"
    max_bytes = settings.MAX_UPLOAD_MB * 1024 * 1024

    total_written = 0
    digest = hashlib.sha256()
    try:
        with dest_path.open("wb") as out_file:
            while True:
                chunk = file.file.read(1024 * 1024)
                if not chunk:
                    break
                total_written += len(chunk)
                if total_written > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"File exceeds the {settings.MAX_UPLOAD_MB} MB upload limit.",
                    )
                digest.update(chunk)
                out_file.write(chunk)

        if total_written == 0:
            raise HTTPException(status_code=400, detail="Uploaded file is empty.")

        profile = profile_file(dest_path, filename=filename, max_upload_mb=settings.MAX_UPLOAD_MB)
    except HTTPException:
        dest_path.unlink(missing_ok=True)
        raise
    except ProfileError as exc:
        dest_path.unlink(missing_ok=True)
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except Exception as exc:
        dest_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="Failed to process file. Check the format and headers.") from exc

    profile_without_preview = _extract_profile_snapshot(profile)

    db_dataset = Dataset(
        id=dataset_id,
        filename=filename,
        file_path=str(dest_path),
        file_sha256=digest.hexdigest(),
        sheet_name=profile["selected_sheet"],
        selected_sheet=profile["selected_sheet"],
        available_sheets_json=json.dumps(profile["available_sheets"]),
        row_count=profile["row_count"],
        col_count=profile["col_count"],
        profile_json=json.dumps(profile_without_preview),
    )
    try:
        response = _build_upload_response(dataset_id, filename, profile)
        db.add(db_dataset)
        db.commit()
        return response
    except Exception:
        db.rollback()
        dest_path.unlink(missing_ok=True)
        raise


def _verify_file(dataset: Dataset) -> str:
    try:
        with Path(dataset.file_path).open("rb") as stream:
            fingerprint = hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError as exc:
        raise HTTPException(404, "Uploaded file is missing or unreadable. Upload it again.") from exc
    if dataset.file_sha256 and fingerprint != dataset.file_sha256:
        raise HTTPException(409, "The saved file changed. Upload it again before continuing.")
    return fingerprint


def _validate_columns(questionnaire: ContextQuestionnaire, profile: dict) -> None:
    columns = {c["name"] for c in profile["columns"]}
    for col in (questionnaire.primary_key_column, questionnaire.date_column):
        if col is not None and col not in columns:
            raise HTTPException(422, "Select a key and date column from the current worksheet.")


@app.post("/api/datasets/{dataset_id}/select-sheet", response_model=DatasetUploadResponse)
def select_dataset_sheet(
    dataset_id: str,
    payload: SelectSheetRequest,
    db: Session = Depends(get_db),
) -> DatasetUploadResponse:
    """Re-profile a specific worksheet of an uploaded .xlsx dataset and update SQLite."""
    dataset = db.get(Dataset, dataset_id)
    if dataset is None:
        raise HTTPException(status_code=404, detail="Dataset not found.")

    file_path = Path(dataset.file_path)
    if file_path.suffix.lower() != ".xlsx":
        raise HTTPException(
            status_code=400,
            detail="Sheet selection is only supported for .xlsx workbooks.",
        )

    fingerprint = _verify_file(dataset)
    settings = get_settings()
    try:
        profile = profile_file(
            file_path,
            filename=dataset.filename,
            max_upload_mb=settings.MAX_UPLOAD_MB,
            sheet_name=payload.sheet_name,
            available_sheets=json.loads(dataset.available_sheets_json or "[]") if dataset.file_sha256 else None,
        )
    except ProfileError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    profile_without_preview = _extract_profile_snapshot(profile)

    dataset.file_sha256 = fingerprint
    dataset.sheet_name = profile["selected_sheet"]
    dataset.selected_sheet = profile["selected_sheet"]
    dataset.available_sheets_json = json.dumps(profile["available_sheets"])
    dataset.row_count = profile["row_count"]
    dataset.col_count = profile["col_count"]
    dataset.profile_json = json.dumps(profile_without_preview)
    db.commit()

    return _build_upload_response(dataset.id, dataset.filename, profile)


@app.post("/api/datasets/{dataset_id}/blueprint", response_model=BlueprintResponse)
def create_blueprint(
    dataset_id: str,
    questionnaire: ContextQuestionnaire,
    db: Session = Depends(get_db),
    use_cloud: bool = True,
) -> BlueprintResponse:
    """Generate a scoring blueprint from metadata-only profile + questionnaire."""
    dataset = db.get(Dataset, dataset_id)
    if dataset is None:
        raise HTTPException(status_code=404, detail="Dataset not found.")

    if not dataset.file_sha256:
        raise HTTPException(409, "This profile predates file verification. Upload the file again.")
    profile = json.loads(dataset.profile_json)
    _validate_columns(questionnaire, profile)
    source_sheet = dataset.selected_sheet or dataset.sheet_name
    # Release the read transaction while waiting on a provider.
    db.commit()
    result = generate_blueprint(
        profile=profile, questionnaire=questionnaire, settings=get_settings(), use_cloud=use_cloud
    )
    db.refresh(dataset)
    if source_sheet != (dataset.selected_sheet or dataset.sheet_name):
        raise HTTPException(409, "The sheet changed during planning. Review the new context.")

    blueprint_id = str(uuid.uuid4())
    db_blueprint = Blueprint(
        id=blueprint_id,
        dataset_id=dataset_id,
        source_sheet=source_sheet,
        provider_used=result["provider_used"],
        model_used=result["model_used"],
        fallback_triggered=result["fallback_triggered"],
        fallback_reason=result["fallback_reason"],
        questionnaire_json=questionnaire.model_dump_json(),
        weights_json=result["weights"].model_dump_json(),
        rules_json=result["suggested_rules"].model_dump_json(),
        rationale_json=json.dumps(
            {
                "overall_strategy": result["overall_strategy"],
                "dimension_rationales": result["dimension_rationales"].model_dump(),
            }
        ),
    )
    db.add(db_blueprint)
    db.commit()

    return BlueprintResponse(
        blueprint_id=blueprint_id,
        dataset_id=dataset_id,
        provider_used=result["provider_used"],
        model_used=result["model_used"],
        fallback_triggered=result["fallback_triggered"],
        fallback_reason=result["fallback_reason"],
        weights=result["weights"],
        overall_strategy=result["overall_strategy"],
        dimension_rationales=result["dimension_rationales"],
        suggested_rules=result["suggested_rules"],
    )


@app.post("/api/datasets/{dataset_id}/score", response_model=QualityReportResponse)
def score_dataset(
    dataset_id: str,
    payload: ScoreRequest,
    db: Session = Depends(get_db),
) -> QualityReportResponse:
    """Run deterministic 6-dimension scoring using the user-confirmed blueprint."""
    dataset = db.get(Dataset, dataset_id)
    if dataset is None:
        raise HTTPException(status_code=404, detail="Dataset not found.")

    blueprint = db.get(Blueprint, payload.blueprint_id)
    if blueprint is None or blueprint.dataset_id != dataset_id:
        raise HTTPException(status_code=404, detail="Blueprint not found for this dataset.")

    target_sheet = dataset.selected_sheet or dataset.sheet_name
    if not dataset.file_sha256 or blueprint.source_sheet != target_sheet:
        raise HTTPException(409, "This blueprint does not match the current sheet. Generate a new blueprint.")
    if payload.questionnaire != ContextQuestionnaire.model_validate_json(blueprint.questionnaire_json):
        raise HTTPException(409, "Context changed. Generate a new blueprint before scoring.")
    # Review permits weight edits and rule switches, never rule replacement.
    approved = SuggestedRules.model_validate_json(blueprint.rules_json)
    for field in SuggestedRules.model_fields:
        original = getattr(approved, field)
        edited = getattr(payload.rules, field)
        if len(original) != len(edited) or any(
            a.model_copy(update={"enabled": b.enabled}) != b for a, b in zip(original, edited)
        ):
            raise HTTPException(422, "The suggested rules changed. Only enable or disable existing rules.")
    profile = json.loads(dataset.profile_json)
    _validate_columns(payload.questionnaire, profile)
    fingerprint = _verify_file(dataset)
    settings = get_settings()
    try:
        df = load_dataset_for_scoring(
            Path(dataset.file_path),
            selected_sheet=target_sheet,
            max_upload_mb=settings.MAX_UPLOAD_MB,
        )
    except ProfileError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    now = datetime.now(timezone.utc)
    config = ApprovedConfiguration(
        **payload.model_dump(),
        selected_sheet=target_sheet,
        filename=dataset.filename,
        file_sha256=fingerprint,
        reference_utc=now.isoformat(),
        scoring_version=SCORING_VERSION,
        warnings=profile.get("warnings", []),
    )
    score_output = run_deterministic_scoring(
        df=df,
        profile=profile,
        weights=payload.weights,
        rules=payload.rules,
        questionnaire=payload.questionnaire,
        reference_now=now,
    )

    return _save_run(db, dataset_id, blueprint, config, score_output, now)


def _save_run(
    db: Session, dataset_id: str, blueprint: Blueprint, config: ApprovedConfiguration,
    score_output: dict, now: datetime,
) -> QualityReportResponse:
    run_id = str(uuid.uuid4())
    db_run = QualityRun(
        id=run_id,
        dataset_id=dataset_id,
        blueprint_id=blueprint.id,
        overall_score=score_output["overall_score"],
        approved_config_json=config.model_dump_json(),
        created_at=now,
        dimension_scores_json=json.dumps([d.model_dump(mode="json") for d in score_output["dimensions"]]),
        column_diagnostics_json=json.dumps([c.model_dump(mode="json") for c in score_output["column_diagnostics"]]),
    )
    db.add(db_run)
    db.commit()
    db.refresh(db_run)

    return QualityReportResponse(
        run_id=run_id,
        dataset_id=dataset_id,
        blueprint_id=blueprint.id,
        overall_score=score_output["overall_score"],
        health_status=score_output["health_status"],
        dimensions=score_output["dimensions"],
        column_diagnostics=score_output["column_diagnostics"],
        provider_used=blueprint.provider_used,
        model_used=blueprint.model_used,
        created_at=now.isoformat(),
        approved_config=config,
    )


@app.get("/api/datasets/{dataset_id}/runs/{run_id}", response_model=QualityReportResponse)
def get_quality_run(
    dataset_id: str,
    run_id: str,
    db: Session = Depends(get_db),
) -> QualityReportResponse:
    """Retrieve a saved deterministic quality scoring run."""
    run = db.get(QualityRun, run_id)
    if run is None or run.dataset_id != dataset_id:
        raise HTTPException(status_code=404, detail="Quality run not found.")

    blueprint = db.get(Blueprint, run.blueprint_id)
    provider_used = blueprint.provider_used if blueprint else "unknown"
    model_used = blueprint.model_used if blueprint else "unknown"

    dimensions = [DimensionResult.model_validate(d) for d in json.loads(run.dimension_scores_json)]
    column_diagnostics = [ColumnDiagnostic.model_validate(c) for c in json.loads(run.column_diagnostics_json)]

    return QualityReportResponse(
        run_id=run.id,
        dataset_id=run.dataset_id,
        blueprint_id=run.blueprint_id,
        overall_score=run.overall_score,
        health_status=classify_health_status(run.overall_score),
        dimensions=dimensions,
        column_diagnostics=column_diagnostics,
        provider_used=provider_used,
        model_used=model_used,
        created_at=run.created_at.replace(tzinfo=timezone.utc).isoformat(),
        approved_config=ApprovedConfiguration.model_validate_json(run.approved_config_json)
        if run.approved_config_json else None,
    )


def _prepare_copy(
    db: Session, dataset_id: str, source_run_id: str, actions: list[CleaningAction], *, replay: bool = False,
):
    source = get_quality_run(dataset_id, source_run_id, db)
    config = source.approved_config
    if not config or config.cleaning or config.scoring_version != SCORING_VERSION:
        raise HTTPException(409, "Start from a verified score of the original dataset.")
    dataset = db.get(Dataset, dataset_id)
    if dataset is None:
        raise HTTPException(404, "Dataset not found.")
    if not replay and config.selected_sheet != (dataset.selected_sheet or dataset.sheet_name):
        raise HTTPException(409, "The sheet changed. Score the current worksheet before cleaning.")
    if not dataset.file_sha256 or _verify_file(dataset) != config.file_sha256:
        raise HTTPException(409, "The upload no longer matches the approved score. Upload it again.")
    # A saved download remains bound to the scored sheet even after a later sheet switch.
    profile = {"columns": [col.model_dump() for col in source.column_diagnostics]}
    try:
        df = load_dataset_for_scoring(
            Path(dataset.file_path), config.selected_sheet, get_settings().MAX_UPLOAD_MB,
        )
        if list(df.columns) != [col.name for col in source.column_diagnostics]:
            raise HTTPException(409, "The columns no longer match this score. Score the dataset again.")
        cleaned, summary = clean_dataframe(df, profile, config, source.run_id, source.overall_score, actions)
    except ProfileError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    except CleaningError as exc:
        raise HTTPException(422, str(exc)) from exc
    return cleaned, summary, config, profile


@app.post("/api/datasets/{dataset_id}/runs/{run_id}/clean", response_model=QualityReportResponse)
def clean_dataset(
    dataset_id: str, run_id: str, payload: CleaningRequest, db: Session = Depends(get_db),
) -> QualityReportResponse:
    """Save a separate score and the selected recipe, without changing the uploaded bytes."""
    cleaned, summary, config, source_profile = _prepare_copy(db, dataset_id, run_id, payload.actions)
    blueprint = db.get(Blueprint, config.blueprint_id)
    if blueprint is None or blueprint.dataset_id != dataset_id or blueprint.source_sheet != config.selected_sheet:
        raise HTTPException(409, "The original blueprint is unavailable. Generate a new blueprint.")
    profile = profile_dataframe(cleaned, summary.filename, config.selected_sheet)
    result = run_deterministic_scoring(
        cleaned, profile, config.weights, config.rules, config.questionnaire,
        datetime.fromisoformat(config.reference_utc), validity_profile=source_profile,
    )
    config.cleaning = summary
    config.warnings = list(dict.fromkeys([*config.warnings, *profile["warnings"]]))
    return _save_run(db, dataset_id, blueprint, config, result, datetime.now(timezone.utc))


@app.get("/api/datasets/{dataset_id}/runs/{run_id}/download", response_class=Response)
def download_cleaned(dataset_id: str, run_id: str, db: Session = Depends(get_db)) -> Response:
    """Replay a saved cleaning recipe locally and return only the scored table."""
    report = get_quality_run(dataset_id, run_id, db)
    config = report.approved_config
    if not config or not config.cleaning:
        raise HTTPException(409, "Create a cleaned copy before downloading.")
    saved = config.cleaning
    cleaned, summary, source, _ = _prepare_copy(db, dataset_id, saved.source_run_id, saved.changes, replay=True)
    if summary != saved or config.file_sha256 != source.file_sha256 or config.selected_sheet != source.selected_sheet:
        raise HTTPException(409, "This copy could not be reproduced. Run cleaning again.")
    content, mime = export_cleaned(cleaned, config.selected_sheet)
    return Response(content, media_type=mime, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(saved.filename, safe='')}",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })


# === Single-Command Demo Mode: Optional Compiled Frontend Static Serving ===
DIST_DIR = BASE_DIR / "frontend" / "dist"
if DIST_DIR.is_dir() and (DIST_DIR / "index.html").is_file():
    assets_dir = DIST_DIR / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"detail": "Not found"})
        candidate = (DIST_DIR / full_path).resolve()
        if full_path and candidate.is_file() and candidate.is_relative_to(DIST_DIR.resolve()):
            return FileResponse(str(candidate))
        return FileResponse(str(DIST_DIR / "index.html"))
