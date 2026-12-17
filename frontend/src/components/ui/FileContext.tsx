import { tableSize } from "../../display";

export function FileContext({ name, rows, columns, sheet, size }: {
  name: string; rows?: number; columns?: number; sheet?: string | null; size?: number;
}) {
  return <div className="file-context data" data-motion="m3">
    <strong>{name}</strong>
    {size !== undefined && <span>{size.toLocaleString()} bytes</span>}
    {rows !== undefined && columns !== undefined && <span>{tableSize(rows, columns)}</span>}
    {sheet && <span>{sheet}</span>}
  </div>;
}
