import { useRef, useState } from "react";
import { Flag } from "./ui/Controls";
import { useScan } from "./ui/motion";

// Fictional, display-only cells. Never substitute a user's preview or the sample files.
const rows = [
  ["order_id", "customer_email", "date", "qty", "amount", "paid"],
  ["1001", "ana@example.com", "Dec 10", "2", "84.00", "yes"],
  ["1002", "leo@example.com", "Dec 10", "3", "96.00", "yes"],
  ["1003", "", "Dec 11", "1", "42.50", "no"],
  ["1004", "li@example.com", "Dec 11", "4", "275.00", "yes"],
  ["1005", "sam@example.com", "Dec 12", "1", "32.00", "yes"],
  ["1005", "raj@example.com", "Dec 12", "3", "68.00", "no"],
  ["1006", "eve@example.com", "Dec 13", "2", "12O.50", "yes"],
];
export const findings = [
  { cell: "B4", label: "Missing value", message: "B4 is missing a customer email." },
  { cell: "A7", label: "Duplicate key", message: "A6 and A7 share the same order ID." },
  { cell: "E8", label: "Fails a check", message: "E8 has a letter O in place of a zero." },
];
const letters="ABCDEF".split("");

export function ExampleSheet() {
  const [hovered, setHovered] = useState("");
  const figure = useRef<HTMLElement>(null);
  useScan(figure, findings);
  return <figure className="example-sheet" ref={figure} data-motion="m1">
    <div className="example-grid" aria-hidden="true">
      <table>
        <colgroup>{[6,16,32,14,8,14,10].map((width,i) => <col key={i} style={{width:width+"%"}}/>)}</colgroup>
        <thead><tr><th/>{letters.map(letter => <th key={letter}>{letter}</th>)}</tr></thead>
        <tbody>{rows.map((row, i) =>
          <tr key={i}>
            <th className={i===5 ? "pair" : undefined}>{i+1}</th>
            {row.map((value,j) => {
              const cell = letters[j] + (i+1);
              const finding = findings.find(f => f.cell === cell);
              return <td key={cell} data-cell={cell} className={value ? undefined : "hatch"}
                onPointerEnter={finding ? () => {
                  if (window.matchMedia?.("(hover:hover) and (pointer:fine)").matches) setHovered(finding.message);
                } : undefined}
                onPointerLeave={finding ? () => setHovered("") : undefined}>
                {value}{finding && <Flag/>}
              </td>;
            })}
          </tr>)}</tbody>
      </table>
      <svg className="scan-box" aria-hidden="true">
        <rect width="1" height="1" vectorEffect="non-scaling-stroke" fill="none" stroke="currentColor" strokeWidth="2"/>
      </svg>
    </div>
    <figcaption>
      <p className="scan-caption detail" aria-hidden="true">{hovered || "Example sheet. Your file is never shown here."}</p>
      <p className="sr-only">Example sheet. Your file is never shown here. {findings.map(f=>f.message).join(" ")}</p>
      <ul className="mark-legend">{findings.map(item=><li key={item.cell}><Flag/>{item.label}</li>)}</ul>
    </figcaption>
  </figure>;
}
