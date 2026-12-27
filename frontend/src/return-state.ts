import { useState, useEffect } from "react";
import { path, secondary } from "./routes";

// Keep only navigation state in this history entry. Never save a draft or grant.
export function useFilter<T>(key: string, initial: T) {
  const [value, set] = useState<T>(
    () => history.state?.filters?.[key] ?? initial,
  );
  useEffect(() => {
    if (value === initial && !(key in (history.state?.filters ?? {}))) return;
    if (history.state?.filters?.[key] === value) return;
    history.replaceState(
      {
        ...history.state,
        filters: { ...history.state?.filters, [key]: value },
      },
      "",
    );
  }, [key, value, initial]);
  return [value, set] as const;
}
if (
  secondary.some(([url]) => url === path) ||
  path === "/inbox" ||
  path === "/"
) {
  history.scrollRestoration = "manual";
  const target = history.state?.returnY;
  const remember = () => {
    if (history.state?.returnY !== scrollY)
      history.replaceState({ ...history.state, returnY: scrollY }, "");
  };
  document.addEventListener(
    "click",
    (event) => {
      if (event.target instanceof Element && event.target.closest("a[href]"))
        remember();
    },
    true,
  );
  let timer = 0;
  window.addEventListener(
    "scroll",
    () => {
      clearTimeout(timer);
      timer = window.setTimeout(remember, 400);
    },
    { passive: true },
  );
  if (target > 0) {
    const observer = new ResizeObserver(() => {
      if (document.documentElement.scrollHeight >= target + innerHeight) {
        window.scrollTo(0, target);
        stop();
      }
    });
    const inputs = ["pointerdown", "wheel", "keydown", "touchstart"];
    function stop() {
      observer.disconnect();
      inputs.forEach((event) => window.removeEventListener(event, stop));
    }
    inputs.forEach((event) =>
      window.addEventListener(event, stop, { passive: true }),
    );
    observer.observe(document.body);
    setTimeout(stop, 10000);
  }
}
