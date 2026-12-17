import { Button } from "./ui/Button";
import { useRef, useState } from "react";
import { count as formatCount } from "../display";

interface FilterProps {
  query: string;
  flagged: boolean;
  setQuery: (query: string) => void;
  setFlagged: (flagged: boolean) => void;
  flagLabel: string;
  count: number;
  total: number;
}

export function useColumnFilter() {
  const [query, setQuery] = useState("");
  const [flagged, setFlagged] = useState(false);
  const filter = query.trim().toLowerCase();
  return {
    controls: { query, setQuery, flagged, setFlagged },
    matches: (name: string, hasFlag: boolean) =>
      (!flagged || hasFlag) && name.toLowerCase().includes(filter),
  };
}

export default function ColumnFilter({ query, flagged, setQuery, setFlagged, flagLabel, count, total }: FilterProps) {
  const search = useRef<HTMLInputElement>(null);
  const clear = () => {
    setQuery("");
    setFlagged(false);
    search.current?.focus();
  };
  return (
    <div className="filters">
      <label className="field">
        <span>Filter columns</span>
        <input type="search" value={query} onChange={event => setQuery(event.target.value)}
          placeholder="Column name" ref={search} />
      </label>
      <label className="check-label">
        <input type="checkbox" checked={flagged} onChange={event => setFlagged(event.target.checked)} />
        {flagLabel}
      </label>
      <div className="filter-results">
        <span role="status" className="detail">{count ? <span className="data">{count.toLocaleString()} of {formatCount(total, "column")}</span> : "No columns match"}</span>
        {(query || flagged) && <Button onClick={clear}>{count ? "Clear filters" : "Clear search"}</Button>}
      </div>
    </div>
  );
}
