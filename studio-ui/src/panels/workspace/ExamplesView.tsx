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

const projects: string[] = ["IDAES", "IDAES Examples", "WaterTAP", "PrOMMiS"];
const previews = new Map<string, Promise<string>>();

function Preview({ example }: { example: ExampleSummary }) {
  const [url, setUrl] = useState("");
  const { id, preview } = example;
  useEffect(() => {
    if (!preview) return;
    let current = true;
    let request = previews.get(id);
    if (!request) {
      request = api
        .examplePreview(id)
        .then((blob) => URL.createObjectURL(blob));
      previews.set(id, request);
      request.catch(() => previews.delete(id));
    }
    request.then(
      (value) => {
        if (current) setUrl(value);
      },
      () => {},
    );
    return () => {
      current = false;
    };
  }, [id, preview]);
  return (
    <div className="example-preview">
      {preview && url && <img src={url} alt="" />}
    </div>
  );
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

  const term = query.trim().toLowerCase();
  const results = examples.filter((e) =>
    [
      e.title,
      e.description,
      e.category,
      e.ecosystem,
      ...(e.thermodynamics ?? []),
    ].some((value) => value.toLowerCase().includes(term)),
  );
  const extra = [
    ...new Set(
      examples
        .map((e) => e.ecosystem)
        .filter((name) => !projects.includes(name)),
    ),
  ].sort();
  const groups = [...projects, ...extra].map((name) => ({
    name,
    categories: [
      ...new Set(
        examples.filter((e) => e.ecosystem === name).map((e) => e.category),
      ),
    ].sort(),
    items: results.filter((e) => e.ecosystem === name),
  }));
  const matches = results.filter(
    (e) =>
      (!source || source === e.ecosystem) &&
      (!category || category === e.category),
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
        <div role="group" aria-label="Project">
          {[{ name: "", items: results, categories: [] }, ...groups].map(
            ({ name, items, categories }) => (
              <button
                key={name}
                type="button"
                aria-pressed={source === name}
                onClick={() => {
                  setSource(name);
                  if (name && !categories.includes(category)) setCategory("");
                }}
              >
                {name || "All"} <span>{items.length}</span>
              </button>
            ),
          )}
        </div>
        <label>
          Category
          <select
            value={category}
            onChange={(event) => setCategory(event.target.value)}
          >
            <option value="">All</option>
            {groups.map(({ name, categories }) => {
              if (!categories.length || (source && source !== name))
                return null;
              const options = categories.map((label) => (
                <option key={label}>{label}</option>
              ));
              return source ? (
                options
              ) : (
                <optgroup key={name} label={name}>
                  {options}
                </optgroup>
              );
            })}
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
      {!pending && !error && !matches.length && (
        <p>
          No matching examples.{" "}
          <button
            type="button"
            onClick={() => {
              setSource("");
              setCategory("");
              setQuery("");
            }}
          >
            Clear filters
          </button>
        </p>
      )}
      {groups.map(({ name, categories }, index) => {
        const items = matches.filter((e) => e.ecosystem === name);
        if (!items.length) return null;
        const id = `example-project-${index}`;
        return (
          <section key={name} className="example-project" aria-labelledby={id}>
            <h2 id={id}>
              {name} <span>{items.length}</span>
            </h2>
            {categories.map((label, i) => {
              const cards = items.filter((e) => e.category === label);
              if (!cards.length) return null;
              return (
                <div className="example-category" key={label}>
                  <h3 id={`${id}-${i}`}>
                    {label} <span>{cards.length}</span>
                  </h3>
                  <div className="example-grid">
                    {cards.map((e) => (
                      <ExampleCard
                        key={e.id}
                        example={e}
                        loading={loading}
                        open={open}
                      />
                    ))}
                  </div>
                </div>
              );
            })}
          </section>
        );
      })}
    </section>
  );
}
function ExampleCard({
  example: e,
  loading,
  open,
}: {
  example: ExampleSummary;
  loading: string | null;
  open: (id: string) => void;
}) {
  return (
    <article>
      <Preview example={e} />
      <div className="example-body">
        <h4>{e.title}</h4>
        <p>{e.description}</p>
        <div>
          {[
            e.units != null && e.units + (e.units === 1 ? " unit" : " units"),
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
      </div>
    </article>
  );
}
