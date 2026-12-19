import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { cardPosition } from "./MapHoverCard";

// What an element says under the mouse: hint("text"), or hint({title, value, rows: [[label, value, tone]], note}).
// Spread the result on any HTML or SVG element. `cut` shows the text only while the element cuts it off.
export const hint = (content, {cut = false} = {}) => content == null ? {}
  : {"data-hint": typeof content === "string" ? content : JSON.stringify(content), ...(cut ? {"data-hint-cut": ""} : {})};

export function readHint(text) {
  if (!text?.startsWith("{")) return text || null;
  try { return JSON.parse(text); } catch { return text; }
}

export function HintBody({ content }) {
  if (typeof content === "string") return content;
  const {title, value, rows, note} = content;
  return <>
    <b className="hover-name">{title}</b>
    {value && <p className="hover-price"><strong>{value}</strong></p>}
    {rows?.length > 0 && <dl>{rows.map(([label, text, tone]) =>
      <div key={label}><dt>{label}</dt><dd className={tone ? "tone-" + tone : undefined}>{text}</dd></div>)}</dl>}
    {note && <p className="hover-caution">{note}</p>}
  </>;
}

// One card for every element with a hint. It opens in the top layer, so it also shows over a dialog.
export default function HoverHint() {
  const [target, setTarget] = useState(null);
  const card = useRef(null);
  useEffect(() => {
    let timer;
    const find = node => {
      const element = node?.closest?.("[data-hint]");
      return element && (!element.hasAttribute("data-hint-cut") || element.scrollWidth > element.clientWidth) ? element : null;
    };
    const hide = () => { clearTimeout(timer); setTarget(null); };
    const show = (element, wait) => {
      clearTimeout(timer);
      if (!element) return setTarget(null);
      timer = setTimeout(() => setTarget(previous => element.isConnected ? element : previous?.isConnected ? previous : null), wait);
    };
    const onOver = event => { if (event.pointerType !== "touch" && !event.buttons) show(find(event.target), 60); };
    const onFocus = event => { if (event.target.matches?.(":focus-visible")) show(find(event.target), 0); };
    // A touch has no hover: pressing a marked word opens its text. Charts already write the pressed month above them.
    const onClick = event => {
      const element = event.pointerType === "touch" ? find(event.target) : null;
      if (element && !element.closest("svg, button")) show(element, 0);
    };
    const listeners = [["pointerover", onOver], ["focusin", onFocus], ["focusout", hide], ["pointerdown", hide],
      ["click", onClick], ["scroll", hide], ["keydown", event => { if (event.key === "Escape") hide(); }]];
    for (const [name, run] of listeners) document.addEventListener(name, run, true);
    document.documentElement.addEventListener("pointerleave", hide);
    return () => {
      clearTimeout(timer);
      for (const [name, run] of listeners) document.removeEventListener(name, run, true);
      document.documentElement.removeEventListener("pointerleave", hide);
    };
  }, []);
  useLayoutEffect(() => {
    const element = card.current;
    if (!element || !target) return;
    if (element.showPopover && !element.matches(":popover-open")) element.showPopover();
    const box = (target.querySelector("[data-hint-point]") || target).getBoundingClientRect();
    const {left, top} = cardPosition(box, [element.offsetWidth, element.offsetHeight], [window.innerWidth, window.innerHeight]);
    element.style.left = left + "px";
    element.style.top = top + "px";
  });
  const content = target ? readHint(target.getAttribute("data-hint")) : null;
  if (!content) return null;
  return <div ref={card} popover="manual" role="tooltip"
    className={"map-hover-card hover-hint" + (typeof content === "string" ? " plain" : "")}><HintBody content={content}/></div>;
}
