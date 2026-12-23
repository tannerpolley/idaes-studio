import { useEffect, useState } from "react";
import type { ExampleSummary } from "../../api/contracts";
import { api } from "../../api/http";
import { loadExample } from "../../state/examples";
import { useStudioStore } from "../../state/studioStore";
import { parseError } from "../../utils/errors";
import "./workspace.css";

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
  const pendingAction = useStudioStore((s) => s.pendingAction);

  useEffect(() => {
    let current = true;
    api
      .examples()
      .then(({ examples }) => {
        if (current) setExamples(examples);
      })
      .catch((e) => {
        if (current) setError(parseError(e).text);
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
      await loadExample(id);
    } catch (e) {
      setError(parseError(e).text);
    } finally {
      setLoading(null);
    }
  }

  const terms = query.trim().toLowerCase().split(/\s+/);
  const results = examples.filter((e) => {
    const text = [
      e.id,
      e.title,
      e.description,
      e.category,
      e.ecosystem,
      ...(e.thermodynamics ?? []),
    ]
      .join("\n")
      .toLowerCase();
    return terms.every((term) => text.includes(term));
  });
  const extra = [
    ...new Set(
      examples
        .map((e) => e.ecosystem)
        .filter((name) => !projects.includes(name)),
    ),
  ].sort();
  const groups = [...projects, ...extra]
    .map((name) => ({
      name,
      categories: [
        ...new Set(
          examples.filter((e) => e.ecosystem === name).map((e) => e.category),
        ),
      ].sort(),
      items: results.filter((e) => e.ecosystem === name),
    }))
    .filter(({ categories }) => categories.length);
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
              if (source && source !== name) return null;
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
                        blocked={pendingAction}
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

const plural = (n: number, noun: string) =>
  n + " " + noun + (n === 1 ? "" : "s");

function ExampleCard({
  example: e,
  loading,
  blocked,
  open,
}: {
  example: ExampleSummary;
  loading: string | null;
  blocked: string | null;
  open: (id: string) => void;
}) {
  const size = [
    e.units != null && plural(e.units, "unit"),
    !!e.streams && plural(e.streams, "stream"),
  ]
    .filter(Boolean)
    .join(" · ");
  const tags = e.thermodynamics?.join(", ");
  const figures = [
    e.solve_time_s != null && Number(e.solve_time_s.toPrecision(2)) + " s",
    e.max_residual != null &&
      "residual " +
        (e.max_residual === 0 ? "0" : e.max_residual.toExponential(1)),
  ].filter((text) => text !== false);
  const solve = figures.join(" · ") || undefined;
  return (
    <article aria-busy={loading === e.id}>
      <Preview example={e} />
      <div className="example-text">
        <h4 title={e.title}>{e.title}</h4>
        <p title={e.description}>{e.description}</p>
      </div>
      <footer>
        <div className="example-meta">
          <div title={solve}>
            <span data-solved={!!e.solved}>
              {e.solved ? "Solved" : "Ready to solve"}
            </span>
            {figures.map((text) => (
              <span className="example-badge" key={text}>
                {text}
              </span>
            ))}
          </div>
          <div title={tags}>
            {size && <span>{size}</span>}
            {tags && <span>{tags}</span>}
          </div>
        </div>
        <button
          disabled={loading !== null || blocked !== null}
          title={blocked ?? undefined}
          onClick={() => open(e.id)}
        >
          {loading === e.id ? "Loading example…" : "Open Example"}
        </button>
      </footer>
    </article>
  );
}
