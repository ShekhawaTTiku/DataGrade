import { Check } from "lucide-react";
import { useRef } from "react";
import { useStepSelection } from "./motion";
import { Button } from "./Button";

export const STEPS = [
  { id: 1, title: "Upload", label: "Upload & Profile" },
  { id: 2, title: "Context", label: "Dataset Context" },
  { id: 3, title: "Blueprint", label: "Blueprint Review" },
  { id: 4, title: "Dashboard", label: "Quality Dashboard" },
] as const;

interface StepBarProps {
  step: number;
  available: readonly boolean[];
  busy: boolean;
  onStep: (id: number) => void;
}

export function StepBar({ step, available, busy, onStep }: StepBarProps) {
  const list = useRef<HTMLOListElement>(null);
  useStepSelection(list, step);
  return <nav className="step-bar" aria-label="Progress" data-motion="m4">
    <ol ref={list} className="steps container-page">
      {STEPS.map(({ id, title, label }) => {
        const current = id === step;
        const complete = id < step && available[id - 1];
        const blocked = !available[id - 1] || busy;
        return <li key={id} className={current ? "current" : ""}>
          {current && <span className="step-selection" aria-hidden="true" />}
          <Button className="step" aria-current={current ? "step" : undefined}
            aria-label={`Step ${id}, ${label}`} aria-disabled={blocked}
            disabled={blocked} onClick={() => onStep(id)}>
            <span className="step-position" aria-hidden="true" data-number={complete ? undefined : id}>
              {complete && <Check size={18} />}
            </span>
            <span className="step-name">{title}</span>
          </Button>
        </li>;
      })}
    </ol>
  </nav>;
}
