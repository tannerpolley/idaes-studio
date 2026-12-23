import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { graphOf } from "../canvas/graph";
import { focusStream, focusUnit } from "../state/navigation";
import { useStudioStore, visibleProjection } from "../state/studioStore";
import { formatStreamName, formatUnitName } from "../utils/engineeringFormat";
import { runAction } from "./MenuBar";

export type Command = {
  group: "Views" | "Equipment" | "Streams" | "Commands";
  title: string;
  hint?: string;
  run: () => unknown;
  disabled?: boolean;
};

/** Jump dialog over views, equipment, streams and menu commands. */
export function CommandSearch({
  commands,
  onClose,
}: {
  commands: Command[];
  onClose: () => void;
}) {
  const model = useStudioStore(visibleProjection);
  const dialog = useRef<HTMLDialogElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  // Layout cleanup runs while the dialog is still attached, so focus returns.
  useLayoutEffect(() => {
    const element = dialog.current!;
    if (element.showModal) element.showModal();
    else element.open = true;
    return () => element.close?.();
  }, []);

  const places = useMemo(() => {
    const { units, arcs } = graphOf(model);
    const unit = (path: string) =>
      formatUnitName(path.replace(/^fs\./, "").split(".")[0]);
    return [
      ...units.map(({ name, type_id }): Command => ({
        group: "Equipment",
        title: formatUnitName(name, type_id),
        run: () => focusUnit(name),
      })),
      ...arcs.map(({ name, source, destination }): Command => ({
        group: "Streams",
        title: formatStreamName(name),
        hint: `${unit(source)} → ${unit(destination)}`,
        run: () => focusStream(name),
      })),
    ];
  }, [model]);

  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const all = [
    ...commands.filter((c) => c.group === "Views"),
    ...places,
    ...commands.filter((c) => c.group === "Commands"),
  ];
  const text = (c: Command) => `${c.title} ${c.hint ?? ""}`.toLowerCase();
  const matches = all.filter(
    (c) => !c.disabled && words.every((word) => text(c).includes(word)),
  );
  // Title matches come before items that only mention the word in their hint.
  const rank = (c: Command) =>
    words.every((word) => c.title.toLowerCase().includes(word)) ? 0 : 1;
  matches.sort((a, b) => rank(a) - rank(b));
  const index = Math.min(active, matches.length - 1);

  function move(next: number) {
    if (!matches.length) return;
    const to = (next + matches.length) % matches.length;
    setActive(to);
    list.current?.children[to]?.scrollIntoView?.({ block: "nearest" });
  }
  function choose(command?: Command) {
    if (!command) return;
    // Close first: a modal dialog takes focus back from whatever opens next.
    flushSync(onClose);
    runAction(command.run);
  }

  return (
    <dialog
      ref={dialog}
      aria-label="Jump To"
      className="desktop-dialog command-search"
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <input
        autoFocus
        role="combobox"
        aria-label="Search commands, equipment and streams"
        aria-expanded="true"
        aria-controls="command-search-list"
        aria-activedescendant={
          matches.length ? "command-search-" + index : undefined
        }
        placeholder="Search commands, equipment and streams"
        value={query}
        onChange={(e) => {
          setQuery(e.target.value);
          setActive(0);
        }}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing) return;
          if (e.key === "ArrowDown") move(index + 1);
          else if (e.key === "ArrowUp") move(index - 1);
          else if (e.key === "Enter") choose(matches[index]);
          else return;
          e.preventDefault();
        }}
      />
      <ul
        ref={list}
        id="command-search-list"
        role="listbox"
        aria-label="Results"
      >
        {matches.map((command, i) => (
          <li
            key={command.group + i + command.title}
            id={"command-search-" + i}
            role="option"
            aria-selected={i === index}
            onPointerMove={() => i !== index && setActive(i)}
            onClick={() => choose(command)}
          >
            <span>{command.title}</span>
            {command.hint && <small>{command.hint}</small>}
            <small>{command.group}</small>
          </li>
        ))}
      </ul>
      {!matches.length && <p role="status">No matches</p>}
    </dialog>
  );
}
