import { useId, type CSSProperties } from "react";
import type { DimensionKey, DimensionResult, QualityReportResponse } from "../../types";

export const dimensionNames: Record<DimensionKey, string> = {
  completeness: "Completeness", uniqueness: "Uniqueness", validity: "Validity",
  timeliness: "Timeliness", consistency: "Consistency", accuracy: "Accuracy",
};

export type StripReport = Pick<QualityReportResponse, "overall_score" | "dimensions">;
type Assessed = DimensionResult & { score: number };
export const isAssessed = (d: DimensionResult): d is Assessed => d.status === "evaluated" && d.score !== null;

interface Segment {
  dimension?: DimensionKey;
  start: number;
  width: number;
  boundary: number;
  hasFindings: boolean;
}

// Chart coordinates only. Never substitute a weighted sum for the server verdict.
export function stripGeometry(report: StripReport): Segment[] {
  const rows = report.dimensions.filter(isAssessed);
  const valid = (value: number) => Number.isFinite(value) && value >= 0 && value <= 100;
  const reconciles = (a: number, b: number) => Math.abs(a - b) <= .010000001;
  const total = rows.reduce((sum, d) => sum + d.effective_weight, 0);
  const area = rows.reduce((sum, d) => sum + d.effective_weight * d.score / 100, 0);
  if (!rows.length || !reconciles(total, 100) || !reconciles(area, report.overall_score)
    || rows.some(d => !valid(d.score) || !valid(d.effective_weight))) {
    return [{start: 0, width: 100, boundary: report.overall_score, hasFindings: rows.some(d => d.issues.length > 0)}];
  }
  let offset = 0;
  return rows.map(d => {
    const start = offset;
    offset += d.effective_weight;
    return { dimension: d.dimension, start, width: d.effective_weight,
      boundary: start + d.effective_weight * d.score / 100, hasFindings: d.issues.length > 0 };
  });
}

function TickPatterns({ id }: { id: string }) {
  return (
    <defs>
      <pattern id={id + "ink"} patternUnits="userSpaceOnUse" width="10" height="32">
        <rect x=".8" width="8.4" height="32" fill="var(--ink)" />
      </pattern>
      {["red","rule"].map(tone => <pattern id={id + tone} key={tone} patternUnits="userSpaceOnUse" width="10" height="32">
        <rect x="1.6" y=".8" width="6.8" height="30.4" stroke={`var(--${tone})`} strokeWidth="1.6" fill="none" />
      </pattern>)}
    </defs>
  );
}

/** A blank scale for the method guide, with no assigned points or score. */
export function EmptyStrip() {
  const id = useId().replace(/:/g, "");
  return <div className="point-track blank-strip">
    <svg viewBox="0 0 1000 32" preserveAspectRatio="none" aria-hidden="true">
      <TickPatterns id={id}/>
      <rect width="1000" height="32" fill={`url(#${id}rule)`}/>
    </svg>
  </div>;
}

export function PointStrip({ report, link = true, previous }: { report: StripReport; link?: boolean; previous?: StripReport }) {
  const id = useId().replace(/:/g, "");
  const segments = stripGeometry(report);
  const before = previous ? stripGeometry(previous) : [];
  const assessed = report.dimensions.filter(isAssessed);
  const segmented = !!segments[0].dimension;
  const desc = assessed.map(d => dimensionNames[d.dimension] + " " + d.score.toFixed(2) + "%").join(", ");
  const label = "Overall " + report.overall_score.toFixed(2) + " out of 100." + (desc ? " " + desc + "." : "");
  // Repeat one point every 10 SVG units across the full strip. All segments
  // use the same origin so a fraction at a boundary never restarts the scale.
  return (
    <div className="point-strip" data-segmented={segmented}>
      {segmented && <div className="point-labels" style={{"--segments": assessed.length} as CSSProperties}>
        {assessed.map(d => {
          const name = dimensionNames[d.dimension];
          const content = <>{name} <span className="number">{d.score.toFixed(2)}%</span></>;
          const props = { className: "point-label", "data-evidence": d.dimension,
            style: {flexGrow: d.effective_weight} };
          return link ? <a key={name} {...props} href={"#dimension-" + d.dimension}
            aria-label={"Go to " + name + " " + d.score.toFixed(2) + "%"}>{content}</a>
            : <span key={name} {...props}>{content}</span>;
        })}
      </div>}
      <div className="point-track" role="img" aria-label={label}>
        <svg viewBox="0 0 1000 32" preserveAspectRatio="none" aria-hidden="true">
          <TickPatterns id={id}/>
          <g className="earned">
            {segments.map(s => <rect key={s.dimension ?? "overall"} x={s.start * 10} y="0"
              width={Math.max(0, s.boundary - s.start) * 10} height="32" fill={`url(#${id}ink)`} />)}
          </g>
          {before.map(old => {
            // Wipe only the previously unearned span that became ink. If boundaries
            // moved after a column removal, simply show the new geometry.
            const next = segments.find(s => s.dimension === old.dimension);
            if (!next || !next.dimension || next.width !== old.width || next.start !== old.start ||
              next.boundary <= old.boundary) return null;
            const bounds = { x: old.boundary * 10, width: (next.boundary - old.boundary) * 10, height: 32 };
            return <g className="recovered" key={next.dimension} opacity="0">
              <rect {...bounds} fill="var(--paper)"/>
              <rect {...bounds} fill={`url(#${id}${old.hasFindings ? "red" : "rule"})`}/>
            </g>;
          })}
          <g className="unearned">
            {segments.map(s => <rect key={s.dimension ?? "overall"} x={s.boundary * 10} y="0"
              width={Math.max(0, s.start + s.width - s.boundary) * 10} height="32"
              fill={`url(#${id}${s.hasFindings ? "red" : "rule"})`} />)}
          </g>
        </svg>
        {segmented && segments.map(s => <span key={s.dimension} className="point-segment"
          data-evidence={s.dimension} style={{left:s.start+"%", width:s.width+"%"}} />)}
      </div>
      <div aria-hidden="true" className="point-scale data-sm"><span>0</span><span>50</span><span>100</span></div>
    </div>
  );
}
