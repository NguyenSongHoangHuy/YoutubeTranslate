// Shared by the popup and the offscreen document. Only numeric usage and model IDs are stored.
const modelQuota = (() => {
  const key = "modelQuota.v1";
  const cloud = "@cf/google/gemma-4-26b-a4b-it";
  const groq = "openai/gpt-oss-20b";
  const limits = new Map([
    ["gemini-3.5-flash-lite", 500], ["gemini-3.1-flash-lite", 500],
    [cloud, 10000], [groq, 100]
  ]);
  const pacific = new Intl.DateTimeFormat("en-CA", { timeZone: "America/Los_Angeles" });

  function load() {
    try {
      return JSON.parse(localStorage.getItem(key)) || {};
    } catch {
      return {};
    }
  }

  function row(state, model, now) {
    const previous = state.rows?.find(item => item.model === model);
    const day = model === cloud ? now.toISOString().slice(0, 10) : pacific.format(now);
    const valid = model === groq ? now.getTime() - previous?.time < 86400000 : previous?.day === day;
    if (valid) return previous;
    return { model, day, used: 0, limit: previous?.limit ?? limits.get(model), time: now.getTime() };
  }

  function record({ models, usage = [] }) {
    try {
      const state = load();
      const now = new Date();
      const ids = models ?? state.models ?? [...limits.keys()];
      const rows = ids.map(model => row(state, model, now));
      for (const event of usage) {
        const item = rows.find(r => r.model === event.model);
        if (!item) continue;
        item.retryAt = event.retryAt || 0;
        item.code = event.code;
        if (event.limit > 0 && item.model !== cloud) item.limit = event.limit;
        if (item.model === groq && Number.isFinite(event.remaining)) {
          item.used = item.limit - event.remaining;
          item.reported = now.getTime();
          item.time = item.reported;
        } else if (event.daily && item.limit && item.model !== cloud) {
          item.used = item.limit;
          item.reported = now.getTime();
        } else if (event.success) {
          if (item.model === cloud) {
            if (Number.isFinite(event.neurons)) item.used += event.neurons;
            else item.incomplete = true;
          } else {
            item.used++;
          }
          item.reported = null;
        }
      }
      localStorage.setItem(key, JSON.stringify({ models: ids, rows }));
    } catch (error) {
      console.warn("Could not save model usage", error.name);
    }
  }

  function read() {
    const state = load();
    const now = new Date();
    return (state.models ?? [...limits.keys()]).map(model => row(state, model, now));
  }
  const statsKey = "lastTranslationStats";
  function saveStats(stats, message = {}) {
    stats.lines += message.translatedCount || 0;
    stats.sizes ??= [0, 0, 0];
    stats.errors ??= [0, 0, 0];
    for (const event of message.usage || []) {
      if (event.summary) continue;
      stats.calls++;
      stats.sizes[(event.size || 1) - 1]++;
      if (event.invalidBatch) stats.errors[0]++;
      else if (event.code === 429) stats.errors[1]++;
      else if (!event.success) stats.errors[2]++;
    }
    try {
      localStorage.setItem(statsKey, JSON.stringify(stats));
    } catch (error) {
      console.warn("Could not save translation stats", error.name);
    }
  }

  function readStats() {
    try {
      const { lines, calls, sizes, errors } = JSON.parse(localStorage.getItem(statsKey) || "{}");
      if (!Number.isSafeInteger(lines) || !Number.isSafeInteger(calls)) return null;
      return { lines, calls, sizes, errors, average: calls ? lines / calls : null,
        saved: lines ? (lines - calls) * 100 / lines : null };
    } catch {
      return null;
    }
  }
  return { read, record, cloud, groq, saveStats, readStats };
})();
