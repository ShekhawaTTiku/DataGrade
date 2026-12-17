import { useId, useState } from "react";
import { Button } from "./ui/Button";

// Short evidence lists use the page scroll. A long list can expand out of its scroll region.
export function useListExpansion(count: number, noun: string) {
  const [expanded, setExpanded] = useState(false);
  const id = useId();
  const long = count > 8;
  const bounded = long && !expanded;
  return {
    listProps: { id, "data-bounded": bounded || undefined, tabIndex: bounded ? 0 : undefined },
    toggle: long && (
      <Button className="list-toggle" aria-expanded={expanded}
        aria-controls={id} onClick={() => setExpanded(!expanded)}>
        {expanded ? "Collapse list" : `Expand all ${count.toLocaleString()} ${noun}`}
      </Button>
    ),
  };
}
