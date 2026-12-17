import { useEffect, useState } from "react";
import { flushSync } from "react-dom";
import type { ExampleSummary } from "../../api/contracts";
import { api } from "../../api/http";
import { refreshManifest, requestCanvas } from "../../state/commands";
import {
  refreshModel,
  refreshStatus,
  setStudio,
} from "../../state/studioStore";
import { message } from "../../utils/engineeringFormat";
import "./workspace.css";

function errorText(error: unknown) {
  return message(error instanceof Error ? error.message : String(error));
}

export default function ExamplesView() {
  const [examples, setExamples] = useState<ExampleSummary[]>([]);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("");
  const [source, setSource] = useState("");
  const [loading, setLoading] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [pending, setPending] = useState(true);

  useEffect(() => {
    let current = true;
    api
      .examples()
      .then(({ examples }) => {
        if (current) setExamples(examples);
      })
      .catch((e) => {
        if (current) setError(errorText(e));
      })
      .finally(() => {
        if (current) setPending(false);
      });
    return () => {
      current = false;
    };
  }, []);

  async function open(id: string) {
    setError("");
    setLoading(id);
    try {
      const result = await api.loadExample(id);
      await Promise.all([refreshModel(), refreshStatus(), refreshManifest()]);
      // Commit the new flowsheet and consume layout before fit replaces it.
      flushSync(() => {
        setStudio({
          activeCenterTab: "Flowsheet",
          selectedUnitId: null,
          selectedArcId: null,
          selectedEnergyId: null,
          paretoPreviewSnapshot: null,
          iterations: [],
          error: null,
          solveStatus: result.solved ? "converged" : null,
        });
        if (result.needs_layout) requestCanvas("layout");
      });
      requestCanvas("fit");
    } catch (e) {
      setError(errorText(e));
    } finally {
      setLoading(null);
    }
  }

  const categories = [...new Set(examples.map((e) => e.category))].sort();
  const term = query.trim().toLowerCase();
  const matches = examples.filter(
    (e) =>
      (!category || category === e.category) &&
      (!source || source === e.ecosystem) &&
      [e.title, e.description, e.category, e.ecosystem, ...(e.thermodynamics ?? [])].some((s) =>
        s.toLowerCase().includes(term),
      ),
  );
  return (
    <section className="examples" aria-label="Example library">
      <header>
        <input
          type="search"
          aria-label="Search examples"
          placeholder="Search examples"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
        <label>
          Category
          <select
            value={category}
            onChange={(event) => setCategory(event.target.value)}
          >
            <option value="">All</option>
            {categories.map((name) => (
              <option key={name}>{name}</option>
            ))}
          </select>
        </label>
        <label>
          Source
          <select
            value={source}
            onChange={(event) => setSource(event.target.value)}
          >
            <option value="">All</option>
            {["IDAES", "IDAES Examples", "WaterTAP", "PrOMMiS"].map((name) => (
              <option key={name}>{name}</option>
            ))}
          </select>
        </label>
        <output>
          {pending
            ? "Loading examples…"
            : matches.length +
              (matches.length === 1 ? " example" : " examples")}
        </output>
      </header>
      {error && <p role="alert">{error}</p>}
      {!pending && !error && !matches.length && <p>No matching examples.</p>}
      <div className="example-grid">
        {matches.map((e) => (
          <article key={e.id}>
            <h2>{e.title}</h2>
            <div className="example-tags">
              <span>{e.category}</span>
              <span>{e.ecosystem}</span>
            </div>
            <p>{e.description}</p>
            <div>
              {[
                e.units != null &&
                  e.units + (e.units === 1 ? " unit" : " units"),
                e.streams != null &&
                  e.streams > 0 &&
                  e.streams + (e.streams === 1 ? " stream" : " streams"),
              ]
                .filter(Boolean)
                .join(" · ")}
            </div>
            {!!e.thermodynamics?.length && (
              <div className="example-tags">
                {e.thermodynamics.map((name) => (
                  <span key={name}>{name}</span>
                ))}
              </div>
            )}
            <footer>
              <span data-solved={!!e.solved}>
                {e.solved ? "Solved" : "Ready to solve"}
              </span>
              <button disabled={loading !== null} onClick={() => open(e.id)}>
                {loading === e.id ? "Loading example…" : "Open Example"}
              </button>
            </footer>
          </article>
        ))}
      </div>
    </section>
  );
}
