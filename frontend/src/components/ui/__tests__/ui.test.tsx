import { describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { DimensionResult } from "../../../types";
import { Button } from "../Button";
import { StepBar } from "../StepBar";
import { PointStrip, stripGeometry } from "../PointStrip";

function result(dimension: DimensionResult["dimension"], effective_weight: number, score: number, count: number): DimensionResult {
  return { dimension, status:"evaluated", effective_weight, score, configured_weight:25,
    checked_count:20, failed_count:count, issues:Array(count).fill({column:null,message:"finding"}), summary:"Checked" };
}
const report = { overall_score:96.89, dimensions:[
  result("completeness",35.72,97.86,2), result("uniqueness",28.57,95,1), result("validity",35.71,97.44,3)
]};

describe("Redline primitives", () => {
  it.each(["link", "primary", "secondary"] as const)("exposes the %s action and a locked busy state", async variant => {
    const action=vi.fn();
    const user=userEvent.setup();
    const view=render(<Button variant={variant} onClick={action}>Apply changes</Button>);
    const control=screen.getByRole("button",{name:"Apply changes"});
    expect(control).toHaveClass("button-" + variant);
    expect(control).toHaveAttribute("type","button");
    await user.click(control);
    view.rerender(<Button variant={variant} onClick={action} busyLabel="Applying changes">Apply changes</Button>);
    expect(control).toBeDisabled();
    expect(control).toHaveAttribute("aria-busy","true");
    expect(control).toHaveTextContent("Applying changes");
    await user.click(control);
    expect(action).toHaveBeenCalledTimes(1);
  });

  it("keeps the ordered progress cells, current step, back navigation and request locks", async () => {
    const step=vi.fn();
    const props={step:2, available:[true,true,false,false], onStep:step};
    const view=render(<StepBar {...props} busy={false}/>);
    const list=within(screen.getByRole("navigation",{name:"Progress"})).getByRole("list");
    expect(list.tagName).toBe("OL");
    const cells=within(list).getAllByRole("button");
    expect(cells).toHaveLength(4);
    expect(cells[1]).toHaveAttribute("aria-current","step");
    expect(cells[2]).toHaveAttribute("aria-disabled","true");
    const user=userEvent.setup();
    await user.click(cells[2]); await user.click(cells[0]);
    expect(step).toHaveBeenCalledTimes(1);
    expect(step).toHaveBeenCalledWith(1);
    view.rerender(<StepBar {...props} busy/>);
    for (const cell of cells) expect(cell).toBeDisabled();
  });

  it("reconciles the sales example while printing the returned values unchanged", () => {
    const geometry=stripGeometry(report);
    expect(geometry.map(s=>s.width)).toEqual([35.72,28.57,35.71]);
    expect(geometry.reduce((n,s)=>n+s.boundary-s.start,0)).toBeCloseTo(96.892916,6);
    render(<PointStrip report={report}/>);
    expect(screen.getByRole("img")).toHaveAccessibleName("Overall 96.89 out of 100. Completeness 97.86%, Uniqueness 95.00%, Validity 97.44%.");
  });

  it("uses an overall strip for mismatched scores, incomplete weights or absent evidence", () => {
    for (const input of [{...report,overall_score:96.88}, {overall_score:0,dimensions:[]},
      {overall_score:34.96,dimensions:report.dimensions.slice(0,1)}]) {
      expect(stripGeometry(input)).toEqual([{start:0,width:100,boundary:input.overall_score,hasFindings:!!input.dimensions.length}]);
    }
    render(<PointStrip report={{...report,overall_score:75}}/>);
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByRole("img")).toHaveAccessibleName(/^Overall 75.00/);
  });

  it("distinguishes a real zero from an unassessed score",()=>{
    const dimensions: DimensionResult[]=[result("validity",100,0,1),{...result("accuracy",0,0,0),status:"not_applicable",score:null}];
    expect(stripGeometry({overall_score:0,dimensions})).toEqual([{dimension:"validity",start:0,width:100,boundary:0,hasFindings:true}]);
  });
});
