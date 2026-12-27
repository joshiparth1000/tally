// Reuse the audited editors from the processor instead of duplicating the
// allocation, mapping, validation and one-time submission behavior in React.
import template from "../../budget/receipt_ui/index.html?raw";
import "../../budget/receipt_ui/receipt.css";
export async function openEditor(
  el: HTMLElement,
  key: string,
  receipt: boolean,
  resume: boolean,
) {
  if (receipt) {
    const main = new DOMParser()
      .parseFromString(template, "text/html")
      .querySelector("main")!;
    main.querySelector("header")?.remove();
    el.replaceChildren(main);
  } else {
    el.innerHTML =
      '<main><div id="feedback" role="alert" tabindex="-1" hidden></div><div id="content" tabindex="-1"><p id="opening">Opening your review…</p></div></main>';
  }
  if (resume) el.dataset.resume = "1";
  el.dataset.grant = key;
  if (receipt) await import("../../budget/receipt_ui/receipt.js");
  else await import("../../budget/receipt_ui/review.js");
}
