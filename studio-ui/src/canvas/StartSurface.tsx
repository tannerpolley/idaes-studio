import { useEffect, useState } from "react";
import { ArrowRight, FlaskConical, Library, Plus } from "lucide-react";
import type { ExampleSummary } from "../api/contracts";
import { api } from "../api/http";
import { loadExample } from "../state/examples";
import { setStudio, showError, useStudioStore } from "../state/studioStore";

function focusSearch() {
  document.querySelector<HTMLInputElement>("[data-palette-search]")?.focus();
}

function addEquipment() {
  const { leftRailOpen, leftRailTab } = useStudioStore.getState();
  if (leftRailOpen && leftRailTab === "Palette") focusSearch();
  else {
    setStudio({ leftRailOpen: true, leftRailTab: "Palette" });
    requestAnimationFrame(focusSearch);
  }
}

export function StartSurface() {
  const pending = useStudioStore((s) => s.pendingAction);
  const [examples, setExamples] = useState<ExampleSummary[] | null>(null);
  const [opening, setOpening] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    api
      .examples()
      .then((r) => {
        if (!live) return;
        const solved = r.examples.filter((e) => e.solved);
        const rest = r.examples.filter((e) => !e.solved);
        setExamples([...solved, ...rest].slice(0, 3));
      })
      // The Examples tab reports a failed list. The other actions still work.
      .catch(() => {
        if (live) setExamples([]);
      });
    return () => {
      live = false;
    };
  }, []);
  async function open(id: string) {
    setOpening(id);
    try {
      await loadExample(id);
    } catch (error) {
      showError(error);
    } finally {
      setOpening(null);
    }
  }
  return (
    <section className="start-surface" aria-label="Start a flowsheet">
      <h2>Open a working example</h2>
      {examples === null && <p role="status">Loading examples…</p>}
      {!!examples?.length && (
        <ul>
          {examples.map(({ id, title, ecosystem, units }) => (
            <li key={id}>
              <button disabled={!!pending} onClick={() => void open(id)}>
                <span>{title}</span>
                <small>
                  {opening === id
                    ? "Opening…"
                    : [
                        ecosystem,
                        units && units + (units === 1 ? " unit" : " units"),
                      ]
                        .filter(Boolean)
                        .join(" · ")}
                </small>
                <ArrowRight aria-hidden />
              </button>
            </li>
          ))}
        </ul>
      )}
      <button
        className="browse"
        onClick={() => setStudio({ activeCenterTab: "Examples" })}
      >
        <Library aria-hidden />
        Browse all examples
      </button>
      <h2>Build from scratch</h2>
      <div className="start-actions">
        <button
          onClick={() =>
            setStudio({ activeCenterTab: "Compounds & Thermodynamics" })
          }
        >
          <FlaskConical aria-hidden />
          Set up compounds &amp; thermodynamics
        </button>
        <button onClick={addEquipment}>
          <Plus aria-hidden />
          Add equipment
        </button>
      </div>
    </section>
  );
}
