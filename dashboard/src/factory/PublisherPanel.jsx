import React, { useEffect, useState } from "react";
import MetadataEditor from "./MetadataEditor.jsx";
import PublicationEditor from "./PublicationEditor.jsx";
export default function PublisherPanel({
  outputs,
  settings,
  act,
  api,
  post,
  refreshJobs,
}) {
  const [data, setData] = useState({ channels: [], publications: [] }),
    [readiness, setReadiness] = useState([]),
    [pubPage, setPubPage] = useState(0),
    [channel, setChannel] = useState(""),
    [saving, setSaving] = useState(false),
    [authorizationErrors, setAuthorizationErrors] = useState([]),
    [selected, setSelected] = useState(""),
    [privacy, setPrivacy] = useState("private"),
    [when, setWhen] = useState(""),
    [policy, setPolicy] = useState({
      daily_limit: 3,
      public_allowed: false,
      automatic: false,
      interval_minutes: 120,
      preferences: {
        review_first: true,
        auto_approve: false,
        timezone: "Europe/Kyiv",
      },
    });
  const pubPageSize = 50;
  const refresh = async (page = pubPage) => setData(await api(`/publisher?limit=${pubPageSize}&offset=${page * pubPageSize}`));
  useEffect(() => {
    let stopped=false,t;
    const poll=async()=>{try{await refresh();}catch{}if(!stopped)t=setTimeout(poll,3000);};
    poll();
    return () => {stopped=true;clearTimeout(t);};
  }, []);
  useEffect(() => {
    if (!channel && data.channels.length === 1)
      chooseChannel(data.channels[0].id);
  }, [data.channels.length]);
  const chooseChannel = (id) => {
    setChannel(id);
    setPrivacy("private");
    setWhen("");
    const c = data.channels.find((c) => c.id === id);
    if (c)
      setPolicy({
        ...c,
        preferences: {
          review_first: true,
          auto_approve: false,
          timezone: "Europe/Kyiv",
          ...c.preferences,
        },
      });
  };
  const available = outputs.filter(
    (o) =>
      o.job.state === "READY" &&
      (o.job.result.cloud_verified || o.validation?.validated === true),
  );
  const current = available.find((o) => `${o.job.id}:${o.index}` === selected);
  const change = (key, value) => setPolicy((p) => ({ ...p, [key]: value }));
  const preference = (key, value) =>
    setPolicy((p) => ({
      ...p,
      preferences: { ...p.preferences, [key]: value },
    }));
  const savedChannel = data.channels.find((entry) => entry.id === channel);
  const publicAllowed = !!savedChannel?.public_allowed;
  const timezone = savedChannel?.preferences?.timezone || "Europe/Kyiv";
  const calendarTime = (value) => {
    try {
      return new Date(value).toLocaleString("uk-UA", { timeZone: timezone });
    } catch {
      return (
        new Date(value).toLocaleString("uk-UA", { timeZone: "UTC" }) + " UTC"
      );
    }
  };
  return (
    <>
      <section>
        <h2>YouTube · підключення каналу</h2>
        {!data.channels.length && (
          <p className="warning">
            YOUTUBE_AUTH_REQUIRED · Відео й метадані залишаються на Drive. Для
            публікації потрібна окрема авторизація YouTube.
          </p>
        )}
        <div className="actions">
          <button
            onClick={() =>
              act(async () => {
                const r = await post("/publisher/discover");
                await refresh();
                setAuthorizationErrors(r.errors);
              })
            }
          >
            Перевірити OAuth і знайти канали
          </button>
          <button
            type="button"
            onClick={() =>
              act(async () => {
                const r = await api("/publisher/readiness");
                setReadiness(r.channels || []);
              })
            }
          >
            Перевірити готовність каналів
          </button>
        </div>
        {readiness.length > 0 && (
          <ul>
            {readiness.map((ch) => (
              <li key={ch.channel_id}>
                <b>{ch.title}</b> ({ch.alias}) · <code>{ch.status}</code>
                {ch.public_allowed ? " · Public дозволено" : " · Лише Private/Unlisted"}
                {ch.reason ? ` · ${ch.reason}` : ""}
              </li>
            ))}
          </ul>
        )}
        {authorizationErrors.map(({alias, error}) => (
          <p className="warning" key={alias}>
            {data.channels.find((entry) => entry.alias === alias)?.title || alias} · {error}
          </p>
        ))}
        <details>
          <summary>Одноразове підключення</summary>
          <p>
            На ПК A використайте завантажений Desktop OAuth client JSON. У
            відкритому Google-вікні власник сам вибирає канал і підтверджує
            доступ.
          </p>
          <code>
            python -m factory.youtube_oauth --client PATH_TO_CLIENT.json
            --output secrets/youtube/main.json --open-browser
          </code>
          <p>Analytics підключається окремим read-only дозволом у Settings.</p>
        </details>
        <label>
          Авторизований канал
          <select
            value={channel}
            onChange={(e) => chooseChannel(e.target.value)}
          >
            <option value="">Виберіть канал</option>
            {data.channels.map((c) => (
              <option key={c.id} value={c.id}>
                {c.title}
              </option>
            ))}
          </select>
        </label>
        {channel && (
          <details>
            <summary>Правила каналу</summary>
            <div className="grid"><label>Назва профілю<input value={policy.preferences.profile_name||''} onChange={e=>preference('profile_name',e.target.value)}/></label><label>Регіон<input value={policy.preferences.target_region||''} onChange={e=>preference('target_region',e.target.value)}/></label><label>Мова каналу<select value={policy.preferences.metadata_language||''} onChange={e=>preference('metadata_language',e.target.value||null)}><option value="">Мова джерела</option>{['en','es','pt-BR','de','ru','uk'].map(l=><option key={l}>{l}</option>)}</select></label><label>Макет за замовчуванням<select value={policy.preferences.editing_preset||'auto'} onChange={e=>preference('editing_preset',e.target.value)}>{['auto','smart','blur','gameplay','crop'].map(p=><option key={p}>{p}</option>)}</select></label></div>
            <div className="grid">
              <label>
                Ліміт на добу
                <input
                  type="number"
                  min="1"
                  max="20"
                  value={policy.daily_limit}
                  onChange={(e) => change("daily_limit", +e.target.value)}
                />
              </label>
              <label>
                Мінімальний інтервал, хв
                <input
                  type="number"
                  min="30"
                  max="1440"
                  value={policy.interval_minutes}
                  onChange={(e) => change("interval_minutes", +e.target.value)}
                />
              </label>
              <label>
                Часовий пояс
                <input
                  value={timezone}
                  onChange={(e) => preference("timezone", e.target.value)}
                />
              </label>
              <label>
                Мова метаданих
                <input
                  value={policy.preferences.metadata_language || ""}
                  placeholder="Мова джерела"
                  onChange={(e) =>
                    preference("metadata_language", e.target.value || null)
                  }
                />
              </label>
            </div>
            <label>
              Постійний підпис каналу
              <textarea
                maxLength="500"
                value={policy.preferences.description_footer || ""}
                onChange={(e) =>
                  preference("description_footer", e.target.value)
                }
              />
            </label>
            <label className="check">
              <input
                type="checkbox"
                checked={!!policy.public_allowed}
                onChange={(e) => {
                  const allowed = e.target.checked;
                  setPolicy((previous) => ({
                    ...previous,
                    public_allowed: allowed,
                    automatic: allowed && previous.automatic,
                  }));
                }}
              />
              Я дозволяю публічні й заплановані публікації на цьому каналі
            </label>
            <label className="check">
              <input
                type="checkbox"
                checked={!!policy.automatic}
                disabled={!policy.public_allowed}
                onChange={(e) => change("automatic", e.target.checked)}
              />
              Увімкнути автоматичний розклад для явно вибраних завдань
            </label>
            <label className="check">
              <input
                type="checkbox"
                checked={!!policy.preferences.auto_approve}
                onChange={(e) => {
                  preference("auto_approve", e.target.checked);
                  preference("review_first", !e.target.checked);
                }}
              />
              Я дозволяю автоматично схвалювати лише результати, які пройшли всі
              редакторські перевірки
            </label>
            <p className="muted">
              Слабкі, heuristic, дубльовані та непідтверджені результати
              потребують ручного перегляду незалежно від цього дозволу.
            </p>
            <button
              disabled={saving}
              onClick={() =>
                act(async () => {
                  setSaving(true);
                  try {
                    const {channel: saved} = await post(`/publisher/channels/${channel}/policy`, {
                      daily_limit: policy.daily_limit,
                      public_allowed: !!policy.public_allowed,
                      automatic: !!policy.automatic,
                      interval_minutes: policy.interval_minutes,
                      preferences: policy.preferences,
                    });
                    setData((previous) => ({
                      ...previous,
                      channels: previous.channels.map((entry) => entry.id === saved.id ? saved : entry),
                    }));
                    if (!saved.public_allowed) {
                      setPrivacy("private");
                      setWhen("");
                    }
                  } finally {
                    setSaving(false);
                  }
                })
              }
            >
              Зберегти правила
            </button>
          </details>
        )}
      </section>
      <section>
        <h2>Готові публікаційні чернетки</h2>
        <label>
          Відео
          <select
            value={selected}
            onChange={(e) => setSelected(e.target.value)}
          >
            <option value="">Виберіть відео</option>
            {available.map((o) => (
              <option
                key={`${o.job.id}:${o.index}`}
                value={`${o.job.id}:${o.index}`}
              >
                {o.title} · {o.job.result.cloud_verified ? "Drive" : "Локальний MP4"} · {o.approved ? "схвалено" : "потрібен перегляд"}
              </option>
            ))}
          </select>
        </label>
        {current && (
          <>
            <MetadataEditor
              job={current.job}
              output={current}
              index={current.index}
              api={api}
              post={post}
              act={act}
              onSaved={refreshJobs}
            />
            {!current.approved && (
              <p className="warning">
                Перевірте чернетку та схваліть результат у Editor.
              </p>
            )}
            {current.thumbnail && (
              <img
                style={{ maxWidth: 240 }}
                alt="Мініатюра відео"
                src={`/api/jobs/${current.job.id}/files/${current.thumbnail.name}`}
              />
            )}
            <div className="grid">
              <label>
                Видимість
                <select
                  value={!publicAllowed && privacy === "public" ? "private" : privacy}
                  onChange={(e) => setPrivacy(e.target.value)}
                >
                  <option value="private">Приватне</option>
                  <option value="unlisted">За посиланням</option>
                  <option value="public" disabled={!publicAllowed}>
                    Публічне
                  </option>
                </select>
              </label>
              <label>
                Публічний реліз · {timezone}
                <input
                  type="datetime-local"
                  disabled={!publicAllowed}
                  value={publicAllowed ? when : ""}
                  onChange={(e) => setWhen(e.target.value)}
                />
              </label>
            </div>
            {!publicAllowed&&<p className="warning">Публічні публікації та розклад вимкнені для цього каналу. У «Правилах каналу» можна окремо дозволити ручний Public; автоматична публікація залишається незалежною.</p>}
            <button
              className="primary"
              disabled={
                !channel || saving || !current.approved || !current.publishing_metadata ||
                (!publicAllowed && (privacy === "public" || !!when))
              }
              onClick={() =>
                act(async () => {
                  const target=data.channels.find(c=>c.id===channel);
                  if(!window.confirm(`Підтвердити публікацію на каналі ${target?.title||channel} (${channel})? Режим: ${when?'scheduled':privacy}.`))return;
                  await post("/publisher/queue", {
                    job: current.job.id,
                    output: current.index,
                    channel,
                    privacy,
                    publish_at_local: when || null,
                  });
                  await refresh();
                })
              }
            >
              Поставити в чергу з готовими метаданими
            </button>
          </>
        )}
      </section>
      <section>
        <h2>Календар публікацій · {timezone}</h2>
        <p>
          Ліміт {policy.daily_limit}/добу · інтервал {policy.interval_minutes}{" "}
          хв · майбутні слоти призначаються через native scheduling YouTube.
        </p>
        <ol>
          {data.publications
            .filter((p) => !channel || p.channel === channel)
            .filter((p) => p.metadata.status.publishAt)
            .sort((a, b) =>
              a.metadata.status.publishAt.localeCompare(
                b.metadata.status.publishAt,
              ),
            )
            .map((p) => (
              <li key={p.id}>
                {calendarTime(p.metadata.status.publishAt)} ·{" "}
                {p.metadata.snippet.title} · {p.state}
              </li>
            ))}
        </ol>
      </section>
      <h2>Черга та історія (сторінка {pubPage + 1})</h2>
      <div className="actions">
        <button type="button" disabled={pubPage === 0} onClick={() => { const p = pubPage - 1; setPubPage(p); refresh(p); }}>Новіші</button>
        <button type="button" disabled={data.publications.length < pubPageSize} onClick={() => { const p = pubPage + 1; setPubPage(p); refresh(p); }}>Старіші</button>
      </div>
      {data.publications.map((p) => (
        <section key={p.id}>
          <b>{p.metadata.snippet.title}</b>
          <p>
            {p.state} ·{" "}
            {p.metadata.status.publishAt || p.metadata.status.privacyStatus}
          </p>
          {p.total > 0 && (
            <>
              <progress value={p.current} max={p.total} />
              <small>
                {p.current.toLocaleString()} / {p.total.toLocaleString()} bytes
              </small>
            </>
          )}
          {p.error && <p className="error">{p.error}</p>}
          {p.thumbnail_status && (
            <p>
              Обкладинка: {p.thumbnail_status.state}
              {p.thumbnail_status.error ? " · " + p.thumbnail_status.error : ""}
            </p>
          )}
          {p.editable && (
            <PublicationEditor
              publication={p}
              publicAllowed={!!data.channels.find((entry) => entry.id === p.channel)?.public_allowed}
              api={api}
              act={act}
              refresh={refresh}
            />
          )}
          <details>
            <summary>Метадані YouTube</summary>
            <p>{p.metadata.snippet.description}</p>
            <p>Теги: {p.metadata.snippet.tags?.join(", ") || "немає"}</p>
            <p>
              Категорія: {p.metadata.snippet.categoryId} ·{" "}
              {p.metadata.snippet.defaultLanguage || "und"} · аудіо{" "}
              {p.metadata.snippet.defaultAudioLanguage || "без мовлення"}
            </p>
          </details>
          {p.video_id && (
            <a
              target="_blank"
              rel="noreferrer"
              href={`https://www.youtube.com/watch?v=${p.video_id}`}
            >
              Переглянути на YouTube
            </a>
          )}
          {p.state === "FAILED" && (
            <button
              onClick={() =>
                act(async () => {
                  await post(`/publisher/${p.id}/retry`);
                  await refresh();
                })
              }
            >
              Продовжити збережену сесію
            </button>
          )}
          {p.state === "UNCERTAIN" && (
            <>
              <p className="warning">
                Перевірте YouTube Studio; ідентифікатор відео збережено.
              </p>
              {p.video_id && (
                <button
                  onClick={() =>
                    act(async () => {
                      await post(`/publisher/${p.id}/reconcile`);
                      await refresh();
                    })
                  }
                >
                  Перевірити вже завантажене відео
                </button>
              )}
            </>
          )}
        </section>
      ))}
    </>
  );
}
