import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  Activity,
  Film,
  FolderOpen,
  ListVideo,
  Plus,
  Settings,
  Upload,
  Scissors,
} from "lucide-react";
import "./factory.css";
import CreatePage from "./factory/CreatePage.jsx";
import StageProgress from "./factory/StageProgress.jsx";
import VoiceSettings from "./factory/VoiceSettings.jsx";
import OutputEditor from "./factory/OutputEditor.jsx";
import EditPlan from "./factory/EditPlan.jsx";
import PublisherPanel from "./factory/PublisherPanel.jsx";
import MetadataEditor from "./factory/MetadataEditor.jsx";
import AnalyticsPanel from "./factory/AnalyticsPanel.jsx";
import StoragePanel from "./factory/StoragePanel.jsx";
import AssetLibrary from "./factory/AssetLibrary.jsx";

async function api(path, options = {}) {
  const response = await fetch("/api" + path, {
    ...options,
    headers: {
      ...(options.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      ...options.headers,
    },
  });
  const body = response.headers
    .get("content-type")
    ?.includes("application/json")
    ? await response.json()
    : {
        detail:
          "Контролер тимчасово недоступний. Перевірте стан контейнерів і повторіть дію.",
      };
  if (!response.ok)
    throw new Error(
      typeof body.detail === "string"
        ? body.detail
        : JSON.stringify(body.detail),
    );
  return body;
}
const post = (path, body = {}) =>
  api(path, { method: "POST", body: JSON.stringify(body) });
const pages = [["Create", Plus], ["Jobs", ListVideo], ["Editor", Scissors], ["Publish", Upload], ["Settings", Settings]];

function ModelConfiguration({ settings, act }) {
  const [ollama, setOllama] = useState(settings?.ollama_model || "qwen2.5:3b");
  const [whisper, setWhisper] = useState(settings?.whisper_model || "small");
  return (
    <>
      <div className="grid">
        <label>
          Модель Ollama
          <input value={ollama} onChange={(e) => setOllama(e.target.value)} />
        </label>
        <label>
          Модель Whisper
          <select value={whisper} onChange={(e) => setWhisper(e.target.value)}>
            {[
              "tiny",
              "base",
              "small",
              "medium",
              "large-v3",
              "large-v3-turbo",
            ].map((m) => (
              <option key={m}>{m}</option>
            ))}
          </select>
        </label>
      </div>
      <button
        onClick={() =>
          act(() =>
            post("/settings/models", {
              ollama_model: ollama,
              whisper_model: whisper,
            }),
          )
        }
      >
        Зберегти вибір моделей
      </button>
      <p className="muted">
        Для 4 GB VRAM рекомендовано small/int8 або CPU. Великі моделі потребують
        додаткової RAM. Зміна застосовується до нових завдань.
      </p>
    </>
  );
}

function JobEvents({ job }) {
  const [open, setOpen] = useState(false),
    [events, setEvents] = useState([]);
  useEffect(() => {
    if (open)
      api("/jobs/" + job.id + "/events")
        .then(setEvents)
        .catch(() => {});
  }, [open, job.id, job.state]);
  return (
    <details onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Етапи та помилки</summary>
      {events.map((event, i) => (
        <p key={i}>
          <small>
            {new Date(event.at * 1000).toLocaleString()} · {event.state}
          </small>
          {event.message}
        </p>
      ))}
    </details>
  );
}

function App() {
  const [readiness, setReadiness] = useState(null);
  const [page, setPage] = useState("Create"),
    [jobs, setJobs] = useState([]),
    [settings, setSettings] = useState(null),
    [backgrounds, setBackgrounds] = useState([]);
  const [auth, setAuth] = useState(false),
    [token, setToken] = useState(""),
    [error, setError] = useState(""),
    [connectionError, setConnectionError] = useState(""),
    [notice, setNotice] = useState(""),
    [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState(null),
    [edits, setEdits] = useState({});
  const [outputIndex,setOutputIndex]=useState(0);
  const [libraryQuery, setLibraryQuery] = useState("");
  const [libraryMode, setLibraryMode] = useState("all");
  const [jobSearch, setJobSearch] = useState("");
  const [jobStateFilter, setJobStateFilter] = useState("all");
  const [jobWorkflowFilter, setJobWorkflowFilter] = useState("all");
  const [jobSort, setJobSort] = useState("created_desc");
  const [jobPage, setJobPage] = useState(0);
  const jobsPerPage = 15;
  const act = async (fn) => {
    setError("");
    setNotice("");
    setBusy(true);
    try {
      return await fn();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const refresh = async (signal) => {
    const [j, s, b] = await Promise.all([
      api("/jobs",{signal}),
      api("/settings",{signal}),
      api("/backgrounds",{signal}),
    ]);
    setJobs(j);
    setSettings(s);
    setBackgrounds(b);
    setAuth(true);
    setConnectionError("");
  };
  useEffect(() => {
    refresh().catch(() => setAuth(false));
  }, []);
  useEffect(() => {
    if (!auth) return;
    const abort=new AbortController();let timer;
    const poll=async()=>{
      try{await refresh(abort.signal);}catch(e){if(!abort.signal.aborted)setConnectionError(e.message);}
      if(!abort.signal.aborted)timer=setTimeout(poll,3000);
    };
    timer=setTimeout(poll,3000);
    return () => {abort.abort();clearTimeout(timer);};
  }, [auth]);
  const active = jobs.filter(
    (j) => !["READY", "FAILED", "BLOCKED", "CANCELLED"].includes(j.state),
  );
  const ready = jobs.filter((j) => j.state === "READY");
  const chosen = jobs.find((j) => j.id === selected) || ready[0] || jobs[0];
  useEffect(()=>{if(!selected&&chosen)setSelected(chosen.id);},[selected,chosen?.id]);
  useEffect(()=>{setOutputIndex(0);},[selected]);
  const outputs = jobs.flatMap((j) =>
    (j.result.outputs || []).map((o, i) => ({ ...o, job: j, index: i })),
  );
  const visualReanalysis = (job, showEvidence = false) => {
    const retry = job.result.visual_reanalysis;
    const active = ["queued", "running"].includes(retry?.status);
    const observations = showEvidence && retry?.evidence?.length
      ? (job.result.candidates || []).filter(candidate => candidate.semantic_score != null && candidate.visual_review?.observation)
      : [];
    const change = (action) => act(async () => {
      await post(`/jobs/${job.id}/${action}`);
      await refresh();
    });
    return <>
      {retry?.status === "queued" && <small role="status">Візуальна перевірка очікує воркера.</small>}
      {retry?.status === "running" && <small role="status">Виконується повторна візуальна перевірка.</small>}
      {['completed','incomplete'].includes(retry?.status) && (
        <small role="status">Модель підтвердила {retry.confirmed} із {retry.pending} моментів.</small>
      )}
      {!!retry?.source_unavailable && <small className="warning">Частина вихідних файлів відсутня або змінилася.</small>}
      {retry?.status === "failed" && <small className="warning">{retry.error}</small>}
      {observations.length > 0 && <details>
        <summary>Спостереження моделі</summary>
        <ul>{observations.map((candidate, index) => (
          <li key={index}>{candidate.start_seconds.toFixed(1)}–{candidate.end_seconds.toFixed(1)} с · {candidate.visual_review.observation}</li>
        ))}</ul>
      </details>}
      {active ? (
        <button type="button" onClick={() => change("cancel")}>Скасувати візуальну перевірку</button>
      ) : job.result.visual_reanalysis_available && (
        <button type="button" onClick={() => change("visual-reanalysis")}>Повторити візуальну перевірку</button>
      )}
    </>;
  };
  const jobRow = (j) => (
    <article className="job" key={j.id}>
      <div>
        <b>{j.result.source?.title || j.request.source}</b>
        <small>
          {j.id.slice(0, 12)} · {j.worker || "Очікує воркера"} ·{" "}
          {j.request.mode}
        </small>
        {j.error && <p className="error">{j.error}</p>}
        {j.result.delivery_state === "LOCAL_ONLY" && <small>Збережено локально · доставку на Google Drive зупинено.</small>}
        {j.result.analysis_outcome === "visual_review_degraded" && (
          <p className="warning">Візуальна перевірка неповна. Потрібен редакторський перегляд.</p>
        )}
        {visualReanalysis(j)}
        {j.state==='QUEUED'&&settings?.workers.some(w=>w.resources?.memory_admission==='WAITING_MEMORY')&&<p className="warning">Воркер очікує вільної RAM. Закрийте зайві програми або виберіть меншу модель; завдання збережене в черзі.</p>}
      </div>
      <span className={"state " + j.state.toLowerCase()}>{j.state}</span>
      <div>
        {j.current != null && j.total > 0 ? (
          <>
            <progress value={j.current} max={j.total} />
            <small>
              {Math.min(100, Math.round((j.current / j.total) * 100))}%
              поточного етапу
            </small>
          </>
        ) : (
          <small>
            {["READY", "FAILED", "BLOCKED", "CANCELLED", "QUEUED", "REVIEW"].includes(
              j.state,
            )
              ? ""
              : "Виконується · тривалість невідома"}
          </small>
        )}
      </div>
      <div className="actions">
        <JobEvents job={j} />
        <button
          onClick={() => {
            setSelected(j.id);
            setPage("Editor");
          }}
        >
          Відкрити
        </button>
        {j.result.can_complete_locally && (
          <button type="button" onClick={() => act(async () => {
            await post(`/jobs/${j.id}/complete-local`);
            await refresh();
          })}>Завершити локально</button>
        )}
        {["FAILED", "BLOCKED", "CANCELLED"].includes(j.state) ? (
          <button
            onClick={() =>
              act(async () => {
                await post("/jobs/" + j.id + "/retry");
                await refresh();
              })
            }
          >
            Повторити
          </button>
        ) : (
          !["READY"].includes(j.state) && !["queued", "running"].includes(j.result.visual_reanalysis?.status) && (
            <button
              onClick={() =>
                act(async () => {
                  await post("/jobs/" + j.id + "/cancel");
                  await refresh();
                })
              }
            >
              Скасувати
            </button>
          )
        )}
      </div>
      <StageProgress job={j} api={api} post={post} onRefresh={refresh} />
    </article>
  );
  if (!auth)
    return (
      <main className="login">
        <Film size={36} />
        <h1>AI Content Factory</h1>
        <p>Приватний контролер · увійдіть із FACTORY_TOKEN</p>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            act(async () => {
              await post("/session", { token });
              setToken("");
              await refresh();
            });
          }}
        >
          <input
            type="password"
            aria-label="Controller token"
            value={token}
            onChange={(e) => setToken(e.target.value)}
            required
          />
          <button disabled={busy}>Увійти</button>
        </form>
        {error && <p className="error">{error}</p>}
      </main>
    );
  return (
    <div className="shell">
      <aside>
        <div className="brand">
          <Film />
          <span>
            CONTENT
            <br />
            <b>FACTORY</b>
          </span>
        </div>
        <nav>
          {pages.map(([p, Icon]) => (
            <button
              className={page === p ? "selected" : ""}
              key={p}
              onClick={() => setPage(p)}
            >
              <Icon size={18} />
              {p}
            </button>
          ))}
        </nav>
        <small>Self-hosted · OpenShorts MIT core</small>
        <button
          onClick={() =>
            act(async () => {
              await api("/session", { method: "DELETE" });
              setAuth(false);
            })
          }
        >
          Вийти
        </button>
      </aside>
      <main>
        <header>
          <div>
            <small>WORKSPACE / {page.toUpperCase()}</small>
            <h1>{page}</h1>
          </div>
          <span className="connection">Контролер підключений</span>
        </header>
        {(error || connectionError) && (
          <div role="alert" className="banner error">
            {error || connectionError}
          </div>
        )}
        {notice && (
          <div role="status" className="banner">
            {notice}
          </div>
        )}
        {page === "Dashboard" && (
          <>
            <div className="stats">
              <section>
                <small>Активні завдання</small>
                <strong>{active.length}</strong>
              </section>
              <section>
                <small>Готові завдання</small>
                <strong>{ready.length}</strong>
              </section>
              <section>
                <small>Вільне місце</small>
                <strong>
                  {((settings?.storage.free_bytes || 0) / 1024 ** 3).toFixed(1)}
                  <em> GB</em>
                </strong>
              </section>
            </div>
            <div className="section-title">
              <h2>Останні завдання</h2>
              <button className="primary" onClick={() => setPage("Create")}>
                Створити відео
              </button>
            </div>
            {jobs.slice(0, 8).map(jobRow)}
            {jobs.length === 0 && (
              <p className="muted">
                Ще немає завдань. Додайте своє відео або URL завершеного VOD.
              </p>
            )}
            <h2>Воркери</h2>
            {settings?.workers.map((w) => (
              <p key={w.id}>
                {w.id} ·{" "}
                {Date.now() / 1000 - w.seen < 120 ? "онлайн" : "немає зв’язку"}
              </p>
            ))}
          </>
        )}
        {page === 'Analytics' && <AnalyticsPanel api={api} post={post} act={act}/>}
        {page === "Create" && (
          <CreatePage
            api={api}
            post={post}
            act={act}
            settings={settings}
            backgrounds={backgrounds}
            onCreated={async (j) => {
              setSelected(j.id);
              await refresh();
              setPage("Jobs");
            }}
          />
        )}
        {page === "Jobs" && (() => {
          const term = jobSearch.trim().toLowerCase();
          const filtered = jobs.filter((j) => {
            if (jobStateFilter === "active" && ["READY", "FAILED", "BLOCKED", "CANCELLED"].includes(j.state)) return false;
            if (!["all", "active"].includes(jobStateFilter) && j.state !== jobStateFilter) return false;
            const wf = j.request.workflow || j.request.mode;
            if (jobWorkflowFilter !== "all" && wf !== jobWorkflowFilter) return false;
            if (term) {
              const hay = `${j.id} ${j.request.source || ""} ${j.result.source?.title || ""}`.toLowerCase();
              if (!hay.includes(term)) return false;
            }
            return true;
          }).sort((a, b) => {
            if (jobSort === "created_asc") return (a.created || 0) - (b.created || 0);
            if (jobSort === "updated_desc") return (b.seen || b.created || 0) - (a.seen || a.created || 0);
            if (jobSort === "state_asc") return String(a.state).localeCompare(String(b.state));
            return (b.created || 0) - (a.created || 0);
          });
          const totalPages = Math.max(1, Math.ceil(filtered.length / jobsPerPage));
          const safePage = Math.min(jobPage, totalPages - 1);
          const visible = filtered.slice(safePage * jobsPerPage, (safePage + 1) * jobsPerPage);
          return (
            <>
              <div className="grid" role="search" aria-label="Фільтр завдань">
                <label>Пошук
                  <input value={jobSearch} placeholder="ID, назва або URL…" onChange={(e) => { setJobSearch(e.target.value); setJobPage(0); }} />
                </label>
                <label>Стан
                  <select value={jobStateFilter} onChange={(e) => { setJobStateFilter(e.target.value); setJobPage(0); }}>
                    <option value="all">Усі ({jobs.length})</option>
                    <option value="active">Активні ({active.length})</option>
                    <option value="READY">READY ({ready.length})</option>
                    <option value="REVIEW">REVIEW</option>
                    <option value="BLOCKED">BLOCKED</option>
                    <option value="FAILED">FAILED</option>
                    <option value="CANCELLED">CANCELLED</option>
                  </select>
                </label>
                <label>Режим
                  <select value={jobWorkflowFilter} onChange={(e) => { setJobWorkflowFilter(e.target.value); setJobPage(0); }}>
                    <option value="all">Усі режими</option>
                    <option value="highlights">Smart Highlights</option>
                    <option value="story">Connect a Story</option>
                    <option value="compilation">Longs Compilation</option>
                  </select>
                </label>
                <label>Сортування
                  <select value={jobSort} onChange={(e) => setJobSort(e.target.value)}>
                    <option value="created_desc">Найновіші спочатку</option>
                    <option value="created_asc">Найстаріші спочатку</option>
                    <option value="updated_desc">Останні оновлення</option>
                    <option value="state_asc">За статусом</option>
                  </select>
                </label>
              </div>
              <small className="muted">Показано {visible.length} із {filtered.length} завдань (сторінка {safePage + 1}/{totalPages}).</small>
              {visible.map(jobRow)}
              {filtered.length === 0 && <p className="muted">Немає завдань за цим фільтром.</p>}
              {totalPages > 1 && (
                <div className="actions">
                  <button type="button" disabled={safePage === 0} onClick={() => setJobPage(safePage - 1)}>Попередня</button>
                  <button type="button" disabled={safePage >= totalPages - 1} onClick={() => setJobPage(safePage + 1)}>Наступна</button>
                </div>
              )}
            </>
          );
        })()}
        {page === "Editor" && (
          <>
            {chosen ? (
              <>
                <select
                  value={chosen.id}
                  onChange={(e) => {
                    setSelected(e.target.value);
                    setOutputIndex(0);
                    setEdits({});
                  }}
                >
                  {jobs.map((j) => (
                    <option key={j.id} value={j.id}>
                      {j.result.source?.title || j.id}
                    </option>
                  ))}
                </select>
                <p>
                  {chosen.result.analysis === "heuristic"
                    ? "Heuristic fallback: локальний LLM недоступний або повернув некоректні дані. Потрібен редакторський перегляд."
                    : chosen.result.analysis}
                </p>
                {chosen.result.selection_summary && <p className="muted">{chosen.result.selection_summary}</p>}
                {chosen.result.analysis_outcome === "visual_review_degraded" && (
                  <p className="warning">Локальна модель не підтвердила всі вибрані моменти. Перегляньте збережені уривки перед схваленням.</p>
                )}
                {visualReanalysis(chosen, true)}
                {chosen.result.signal_coverage && <small>
                  Візуальний і звуковий аналіз охопив {chosen.result.signal_coverage.scanned_seconds} з {chosen.result.signal_coverage.source_seconds} сек.
                </small>}
                {(chosen.result.candidates || []).some((c) => c.editorial_review_required || c.selection_method === "heuristic" || c.score < 50 || c.confidence < .6) && (
                  <p className="warning">Відбір або назва потребує редакторської перевірки. Перевірте уривок і назву перед схваленням; автоматична публікація таких уривків очікує схвалення.</p>
                )}
                {chosen.error && <p className="error">{chosen.error}</p>}
                {!!chosen.result.previous_timeline_outputs?.length && (
                  <div className="actions">
                    {chosen.result.previous_timeline_outputs.map((output) => (
                      <a key={output.name} download href={`/api/jobs/${chosen.id}/files/${encodeURIComponent(output.name)}`}>
                        Завантажити попередній експорт · {output.title || output.name}
                      </a>
                    ))}
                  </div>
                )}
                {chosen.state==='REVIEW' && chosen.result.edit_plan && <EditPlan
                  key={chosen.id+':'+chosen.result.edit_plan.revision}
                  job={chosen} api={api} post={post} act={act} onSaved={refresh}/>}
                {chosen.state==='READY' && !chosen.request.save_drive && chosen.result.edit_plan && <details>
                  <summary>Редагувати збережений монтаж</summary>
                  <EditPlan key={chosen.id+':'+chosen.result.edit_plan.revision}
                    job={chosen} api={api} post={post} act={act} onSaved={refresh}/>
                  {chosen.result.render_timeline && <button type="button" onClick={()=>act(async()=>{
                    await post(`/jobs/${chosen.id}/timeline/${chosen.result.render_timeline.revision}/render`,{});
                    await refresh();
                  })}>Повторити експорт цієї ревізії</button>}
                </details>}
                {!!chosen.result.outputs?.length && <label>Уривок<select value={outputIndex} onChange={e=>setOutputIndex(+e.target.value)}>{(chosen.result.outputs||[]).map((o,i)=><option key={o.name} value={i}>{i+1}. {o.title}</option>)}</select></label>}
                <div className="outputs">
                  {(chosen.result.outputs || []).map((o, i) => i===Math.min(outputIndex,(chosen.result.outputs||[]).length-1) && (
                    <section key={`${chosen.id}:${o.name}`}>
                      <video
                        controls
                        preload="none"
                        src={"/api/jobs/" + chosen.id + "/files/" + o.name}
                      />
                      {o.drive && (
                        <a
                          target="_blank"
                          rel="noreferrer"
                          href={
                            o.drive?.webViewLink ||
                            "https://drive.google.com/file/d/" +
                              o.drive?.id +
                              "/view"
                          }
                        >
                          Переглянути в Google Drive
                        </a>
                      )}
                      <h3>{o.title}</h3>
                      <MetadataEditor job={chosen} output={o} index={i} api={api} post={post} act={act} onSaved={refresh}/>
                      <OutputEditor
                        job={chosen}
                        output={o}
                        api={api}
                        backgrounds={backgrounds}
                        settings={settings}
                        index={i}
                        act={act}
                        post={post}
                        onCreated={async (j) => {
                          setSelected(j.id);
                          await refresh();
                          setPage("Jobs");
                        }}
                      />
                      <div className="actions">
                        <a href={"/api/jobs/" + chosen.id + "/files/" + o.name}>
                          MP4
                        </a>
                        <button
                          disabled={chosen.state !== "READY"}
                          onClick={() =>
                            act(async () => {
                              await post(
                                `/jobs/${chosen.id}/outputs/${i}/approve`,
                                { approved: !o.approved },
                              );
                              await refresh();
                            })
                          }
                        >
                          {o.approved ? "Скасувати схвалення" : "Схвалити"}
                        </button>
                      </div>
                    </section>
                  ))}
                </div>
                {chosen.state!=='REVIEW' && chosen.request.workflow!=='compilation' && chosen.request.workflow!=='story' && <><h2>Кандидати та повторний монтаж</h2>
                {(chosen.result.candidates || []).map((c, i) => (
                  <section className="candidate" key={i}>
                    <b>{c.title}</b>
                    <small>
                      Оцінка: {c.score ?? "ручний інтервал"} · {c.reason}
                    </small>
                    <div className="grid">
                      <label>
                        Початок від початку аналізу, сек
                        <input
                          type="number"
                          step="0.1"
                          value={edits[i]?.[0] ?? c.start_seconds}
                          onChange={(e) =>
                            setEdits((v) => ({
                              ...v,
                              [i]: [
                                +e.target.value,
                                v[i]?.[1] ?? c.end_seconds,
                              ],
                            }))
                          }
                        />
                      </label>
                      <label>
                        Кінець, сек
                        <input
                          type="number"
                          step="0.1"
                          value={edits[i]?.[1] ?? c.end_seconds}
                          onChange={(e) =>
                            setEdits((v) => ({
                              ...v,
                              [i]: [
                                v[i]?.[0] ?? c.start_seconds,
                                +e.target.value,
                              ],
                            }))
                          }
                        />
                      </label>
                    </div>
                    <button
                      disabled={
                        chosen.result.cloud_verified &&
                        chosen.request.source.startsWith("upload:")
                      }
                      title={
                        chosen.result.cloud_verified &&
                        chosen.request.source.startsWith("upload:")
                          ? "Локальне джерело очищено після Drive upload; завантажте його повторно."
                          : ""
                      }
                      onClick={() =>
                        act(async () => {
                          const range = edits[i] || [
                            c.start_seconds,
                            c.end_seconds,
                          ];
                          const j = await post("/jobs", {
                            ...chosen.request,
                            review_before_render: false,
                            intervals: [
                              [
                                range[0] + chosen.request.start,
                                range[1] + chosen.request.start,
                              ],
                            ],
                          });
                          setSelected(j.id);
                          await refresh();
                          setPage("Jobs");
                        })
                      }
                    >
                      Рендер цього інтервалу
                    </button>
                  </section>
                ))}</>}
                {["json", "srt", "vtt"].map((ext) => (
                  <a
                    className="export"
                    key={ext}
                    href={"/api/jobs/" + chosen.id + "/files/transcript." + ext}
                  >
                    Transcript {ext.toUpperCase()}
                  </a>
                ))}
              </>
            ) : (
              <p className="muted">Створіть завдання, щоб відкрити редактор.</p>
            )}
          </>
        )}
        {page === "Library" && (
          <>
            <div className="grid">
              <label>
                Пошук у бібліотеці
                <input
                  value={libraryQuery}
                  onChange={(e) => setLibraryQuery(e.target.value)}
                  placeholder="Назва, мова або джерело"
                />
              </label>
              <label>
                Формат
                <select
                  value={libraryMode}
                  onChange={(e) => setLibraryMode(e.target.value)}
                >
                  <option value="all">Усі</option>
                  <option value="shorts">Shorts</option>
                  <option value="longs">Longs</option>
                </select>
              </label>
            </div>
            <div className="outputs">
              {outputs
                .filter(
                  (o) =>
                    (libraryMode === "all" ||
                      o.job.request.mode === libraryMode) &&
                    [o.title, o.job.result.language, o.job.request.source]
                      .join(" ")
                      .toLocaleLowerCase()
                      .includes(libraryQuery.toLocaleLowerCase()),
                )
                .map((o) => (
                  <section key={o.job.id + o.name}>
                    {o.thumbnail && (
                      <img
                        alt={o.title}
                        style={{
                          width: "100%",
                          maxHeight: 240,
                          objectFit: "contain",
                        }}
                        src={
                          "/api/jobs/" + o.job.id + "/files/" + o.thumbnail.name
                        }
                      />
                    )}
                    <h3>{o.title}</h3>
                    <p>
                      {o.job.result.language} · {o.job.request.mode} ·{" "}
                      {o.approved ? "Схвалено" : "Очікує перевірки"}
                    </p>
                    <button
                      onClick={() => {
                        setSelected(o.job.id);
                        setPage("Editor");
                      }}
                    >
                      Відкрити
                    </button>
                    {o.drive && (
                      <a
                        target="_blank"
                        rel="noreferrer"
                        href={
                          o.drive.webViewLink ||
                          "https://drive.google.com/file/d/" +
                            o.drive.id +
                            "/view"
                        }
                      >
                        Google Drive
                      </a>
                    )}
                  </section>
                ))}
            </div>
            {outputs.length === 0 && (
              <p className="muted">Готових відео ще немає.</p>
            )}
          </>
        )}
        {page === "Publish" && (
          <PublisherPanel outputs={outputs} settings={settings} act={act} api={api} post={post} refreshJobs={refresh} />
        )}
        {page === "Settings" && (
          <>
            <section>
              <h2>Додаткові розділи</h2><div className="actions">{['Dashboard','Library','Analytics'].map(name=><button key={name} onClick={()=>setPage(name)}>{name}</button>)}</div>
              <h2>Стан інтеграцій</h2>
              <button disabled={busy} onClick={() => act(async () => setReadiness(await api('/readiness')))}>
                Перевірити підключення
              </button>
              {['Google Drive', 'YouTube', 'Analytics'].map(name => (
                <p key={name}>{name}: {readiness?.[name] || 'NOT_CHECKED'}</p>
              ))}
              <p>Drive: підключіть наявний OAuth у розділі Google Drive нижче. YouTube: окремий Desktop OAuth у Publisher. Analytics: окремий read-only OAuth у Analytics. Помилки авторизації цих сервісів не блокують локальний рендер.</p>
            </section>
            <section>
              <h2>Google Drive</h2>
              <p>
                {settings?.drive_configured
                  ? "Файл авторизації підключено; перевірте доступ."
                  : "Авторизацію не підключено. Вкажіть DRIVE_TOKEN_FILE з наявним authorized-user JSON; файл монтується read-only."}
              </p>
              <button
                onClick={() =>
                  act(async () => {
                    await post("/settings/check-drive");
                    setNotice("Google Drive: доступ підтверджено");
                  })
                }
              >
                Перевірити доступ
              </button>
            </section>
            <section>
              <h2>Local AI</h2>
              <ModelConfiguration settings={settings} act={act} />
              <p>
                Ollama · {settings?.ollama_model} ·{" "}
                {settings?.inference_mode === "0"
                  ? "CPU"
                  : "bounded GPU offload"}
              </p>
              <button
                onClick={() =>
                  act(async () => {
                    const result = await post("/settings/check-ollama");
                    setNotice(
                      result.available ? "Модель доступна" : result.action,
                    );
                  })
                }
              >
                Перевірити модель
              </button>
              <button
                disabled={["CONNECTING", "DOWNLOADING"].includes(
                  settings?.model_setup?.state,
                )}
                onClick={() =>
                  act(async () => {
                    await post("/settings/setup-model");
                    setNotice(
                      "Завантаження моделі запущено. Прогрес з’явиться нижче.",
                    );
                  })
                }
              >
                Завантажити налаштовану модель
              </button>
              {settings?.model_setup && (
                <p>
                  {settings.model_setup.state} ·{" "}
                  {settings.model_setup.status || settings.model_setup.error}
                </p>
              )}
              {settings?.model_setup?.total > 0 && (
                <progress
                  value={settings.model_setup.current || 0}
                  max={settings.model_setup.total}
                />
              )}
            </section>
            <AssetLibrary api={api} post={post} act={act}/>
            <StoragePanel api={api} post={post} act={act}/>
            <VoiceSettings settings={settings} post={post} act={act} />
            <section>
              <h2>Ресурси та обмеження</h2>
              <p>
                Scratch:{" "}
                {((settings?.storage.scratch_bytes || 0) / 1024 ** 3).toFixed(
                  2,
                )}{" "}
                /{" "}
                {((settings?.storage.budget_bytes || 0) / 1024 ** 3).toFixed(0)}{" "}
                GB
              </p>
              {settings?.notes.map((n) => (
                <p key={n}>{n}</p>
              ))}
              <p>
                Налаштування моделей, лімітів та авторизації: файл .env і
                перезапуск Compose.
              </p>
            </section>
          </>
        )}
      </main>
    </div>
  );
}
createRoot(document.getElementById("root")).render(<App />);
