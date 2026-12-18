/**
 * Pointer-driven drag-to-reorder with live feedback.
 *
 * While an item is dragged, a lifted copy follows the pointer and the other items slide aside
 * (FLIP animation) to open a gap where it will land. Releasing drops it into the gap; Escape
 * cancels. Works with mouse, pen and touch (touch starts after a short press so the page can
 * still scroll).
 */

export interface SortableOptions {
  /** Selector for the reorderable children of the container. */
  items: string;
  /** Called after a drop that changed the order, with the item's old and new index. */
  onReorder(from: number, to: number): void;
}

const ANIM_MS = 180;
const START_DISTANCE = 6;
const TOUCH_HOLD_MS = 220;
const reduceMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;

export function sortable(container: HTMLElement, opts: SortableOptions): void {
  const list = () => Array.from(container.querySelectorAll<HTMLElement>(`:scope > ${opts.items}:not(.sort-ghost)`));

  // Stop the browser's own drag of images and links inside items.
  container.addEventListener("dragstart", (e) => {
    if ((e.target as Element).closest?.(opts.items)) e.preventDefault();
  });

  container.addEventListener("pointerdown", (down) => {
    if (down.button !== 0 || !down.isPrimary) return;
    const target = down.target as HTMLElement;
    if (target.closest("button, input, select, textarea, a")) return;
    const item = target.closest<HTMLElement>(opts.items);
    if (!item || item.parentElement !== container || item.classList.contains("sort-ghost")) return;
    if (list().length < 2) return;

    const touch = down.pointerType === "touch";
    let armed = !touch; // touch must be held still briefly first
    let holdTimer = 0;
    if (touch) holdTimer = window.setTimeout(() => ((armed = true), begin(down.clientX, down.clientY)), TOUCH_HOLD_MS);

    let drag: Drag | null = null;

    const move = (e: PointerEvent) => {
      if (e.pointerId !== down.pointerId) return;
      if (!drag) {
        const far = Math.hypot(e.clientX - down.clientX, e.clientY - down.clientY) > START_DISTANCE;
        if (!armed) {
          if (far) cleanup(); // the finger moved first: it's a scroll, not a drag
          return;
        }
        if (!far) return;
        begin(e.clientX, e.clientY);
      }
      drag?.move(e.clientX, e.clientY);
    };
    const up = (e: PointerEvent) => {
      if (e.pointerId !== down.pointerId) return;
      const d = drag;
      cleanup();
      d?.finish(e.type !== "pointercancel");
    };
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || !drag) return;
      e.preventDefault();
      const d = drag;
      cleanup();
      d.finish(false);
    };
    const blockTouchScroll = (e: TouchEvent) => drag && e.cancelable && e.preventDefault();

    function begin(x: number, y: number) {
      if (drag) return;
      drag = startDrag(container, item!, list, opts, x, y, down.clientX, down.clientY);
    }
    function cleanup() {
      clearTimeout(holdTimer);
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
      window.removeEventListener("keydown", key, true);
      window.removeEventListener("touchmove", blockTouchScroll);
      drag = null;
    }

    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
    window.addEventListener("keydown", key, true);
    window.addEventListener("touchmove", blockTouchScroll, { passive: false });
  });
}

interface Drag {
  move(x: number, y: number): void;
  finish(commit: boolean): void;
}

function startDrag(
  container: HTMLElement,
  item: HTMLElement,
  list: () => HTMLElement[],
  opts: SortableOptions,
  x: number,
  y: number,
  originX: number,
  originY: number,
): Drag {
  const startOrder = list();
  const from = startOrder.indexOf(item);
  const startNext = item.nextSibling;
  const rect = item.getBoundingClientRect();
  const grabX = originX - rect.left;
  const grabY = originY - rect.top;

  // The floating copy that follows the pointer.
  const ghost = item.cloneNode(true) as HTMLElement;
  ghost.classList.add("sort-ghost");
  ghost.removeAttribute("id");
  ghost.setAttribute("aria-hidden", "true");
  Object.assign(ghost.style, { position: "fixed", left: "0", top: "0", width: `${rect.width}px`, height: `${rect.height}px`, margin: "0", zIndex: "1000", pointerEvents: "none", boxSizing: "border-box" });
  container.append(ghost); // inside the container so its styles still apply
  item.classList.add("sort-placeholder");
  container.classList.add("sorting");
  document.documentElement.classList.add("sort-active");

  let px = x;
  let py = y;
  let scrollRaf = 0;

  const place = () => (ghost.style.transform = `translate(${px - grabX}px, ${py - grabY}px)`);
  place();

  /** Move the placeholder to the slot under the pointer, sliding the others aside. */
  function reposition() {
    const items = list();
    const cur = items.indexOf(item);
    let hit = -1;
    // Hit-test against layout boxes, ignoring in-flight transforms, so the gap doesn't flicker.
    const boxes = items.map(layoutBox);
    for (let i = 0; i < boxes.length; i++) {
      const b = boxes[i];
      if (px >= b.left && px <= b.right && py >= b.top && py <= b.bottom) {
        hit = i;
        break;
      }
    }
    if (hit < 0) {
      const last = boxes[boxes.length - 1];
      const pastEnd = py > last.bottom || (py >= last.top && px > last.right);
      if (!pastEnd) return;
      hit = items.length - 1;
    }
    if (hit === cur) return;
    // Only swap once the pointer is past the middle of the target, along the direction of travel.
    const b = boxes[hit];
    const sameRow = Math.abs(b.top - boxes[cur].top) < 4;
    if (sameRow) {
      const mid = (b.left + b.right) / 2;
      if (hit > cur ? px < mid : px > mid) return;
    } else if (b.right - b.left > container.clientWidth * 0.6) {
      // Single-column lists: use the vertical midpoint.
      const mid = (b.top + b.bottom) / 2;
      if (hit > cur ? py < mid : py > mid) return;
    }
    flip(items, () => {
      const ref = items[hit];
      if (hit > cur) ref.after(item);
      else ref.before(item);
    });
  }

  /** Scroll the page when the pointer is near the top or bottom of the window. */
  function autoScroll() {
    cancelAnimationFrame(scrollRaf);
    const edge = 60;
    const speed = py < edge ? -(edge - py) / 3 : py > innerHeight - edge ? (py - (innerHeight - edge)) / 3 : 0;
    if (!speed) return;
    scrollRaf = requestAnimationFrame(() => {
      window.scrollBy(0, speed);
      reposition();
      autoScroll();
    });
  }

  return {
    move(nx, ny) {
      px = nx;
      py = ny;
      place();
      reposition();
      autoScroll();
    },
    finish(commit) {
      cancelAnimationFrame(scrollRaf);
      if (!commit) {
        flip(list(), () => container.insertBefore(item, startNext && startNext.parentNode === container ? startNext : null));
      }
      const to = list().indexOf(item);
      const target = item.getBoundingClientRect();
      const done = () => {
        ghost.remove();
        item.classList.remove("sort-placeholder");
        container.classList.remove("sorting");
        document.documentElement.classList.remove("sort-active");
        if (commit && to !== from) opts.onReorder(from, to);
      };
      if (reduceMotion()) return done();
      // Settle the floating copy into its slot before handing over.
      ghost.classList.add("settling");
      ghost.style.transition = `transform ${ANIM_MS}ms ease, box-shadow ${ANIM_MS}ms ease`;
      ghost.style.transform = `translate(${target.left}px, ${target.top}px)`;
      let ended = false;
      const end = () => !ended && ((ended = true), done());
      ghost.addEventListener("transitionend", end, { once: true });
      setTimeout(end, ANIM_MS + 60);
    },
  };
}

/** The element's box in viewport coordinates without any transform applied. */
function layoutBox(el: HTMLElement) {
  const r = el.getBoundingClientRect();
  const t = getComputedStyle(el).transform;
  if (!t || t === "none") return r;
  const m = new DOMMatrixReadOnly(t);
  return new DOMRect(r.left - m.m41, r.top - m.m42, r.width, r.height);
}

/** Run a DOM change and animate every item from where it was to where it ends up. */
function flip(items: HTMLElement[], change: () => void) {
  if (reduceMotion()) return change();
  const before = new Map(items.map((el) => [el, el.getBoundingClientRect()]));
  change();
  for (const el of items) {
    const a = before.get(el)!;
    el.style.transition = "none";
    el.style.transform = "";
    const b = el.getBoundingClientRect();
    const dx = a.left - b.left;
    const dy = a.top - b.top;
    if (!dx && !dy) {
      el.style.transition = "";
      continue;
    }
    el.style.transform = `translate(${dx}px, ${dy}px)`;
    void el.offsetWidth; // commit the starting position
    el.style.transition = `transform ${ANIM_MS}ms ease`;
    el.style.transform = "";
    el.addEventListener("transitionend", () => (el.style.transition = ""), { once: true });
  }
}
