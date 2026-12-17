import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import App from "./App";

const root = createRoot(document.getElementById("root")!);
if (import.meta.env.DEV && location.pathname === "/__system") {
  void import("./dev/System").then(({ default: System }) => root.render(<StrictMode><System /></StrictMode>));
} else {
  root.render(<StrictMode><App /></StrictMode>);
}
