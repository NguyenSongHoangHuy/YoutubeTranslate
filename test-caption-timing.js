const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const test = require("node:test");

function capture() {
  let receive, now = 0, timer, rows;
  const chrome = {
    runtime: {
      id: "test", onMessage: { addListener(fn) { receive = fn; } },
      onConnect: { addListener() {} }
    },
    tabs: { async sendMessage(tab, message) { rows = message.rows; } },
    storage: { onChanged: { addListener() {} } }
  };
  const env = vm.createContext({
    chrome, performance: { now: () => now },
    setTimeout(fn, ms) { timer = { fn, at: now + ms }; return timer; },
    clearTimeout(id) { if (timer === id) timer = undefined; }
  });
  vm.runInContext(fs.readFileSync(process.env.TEST_BACKGROUND || "background.js", "utf8"), env);
  return {
    send(id, words = 1, extra = {}) {
      receive({ target: "background", type: "CAPTION", tabId: 1, id,
        text: "ch\u1eef ".repeat(words), ...extra }, { id: "test" });
    },
    ids: () => Array.from(rows, row => row.id),
    tick(ms) {
      const end = now + ms;
      while (timer && timer.at <= end) {
        now = timer.at;
        const fn = timer.fn;
        timer = undefined;
        fn();
      }
      now = end;
    },
    float() {
      env.native = { postMessage(message) { rows = message.rows; } };
      vm.runInContext("host = native; setFloating(true)", env);
    }
  };
}

test("session statistics include retries and cached lines but exclude summaries", () => {
  const storage = new Map();
  const env = { localStorage: { getItem: k => storage.get(k), setItem: (k,v) => storage.set(k,v) } };
  const quota = vm.runInNewContext(fs.readFileSync(process.env.TEST_QUOTA || "quota.js", "utf8") + "\nmodelQuota", env);
  const stats = { lines: 0, calls: 0 };
  quota.saveStats(stats, { usage: [{summary:true}, {code:429, size:3}, {success:true, size:3}], translatedCount: 3 });
  quota.saveStats(stats, { translatedCount: 1 });
  assert.deepEqual(JSON.parse(JSON.stringify(quota.readStats())), {
    lines:4, calls:2, average:2, saved:50, sizes:[0,0,2], errors:[0,1,0]
  });
  quota.saveStats(stats, {usage:[{invalidBatch:true,size:2}, {code:503}]});
  assert.deepEqual(Array.from(quota.readStats().errors), [1,1,1]);
  quota.saveStats({lines:0, calls:0});
  assert.equal(quota.readStats().saved, null);
});

test("minimum reading time at each word threshold", () => {
  for (const [words, duration] of [[9,2000],[10,3000],[20,3000],[21,4000],[30,4000],[31,5000]]) {
    const c = capture();
    c.send(1, words);
    c.tick(500);
    c.send(2);
    c.tick(duration - 501);
    assert.deepEqual(c.ids(), [1]);
    c.tick(1);
    assert.deepEqual(c.ids(), [1, 2]);
  }
});

test("previews update immediately, switching displays preserves timing, stop clears queue", () => {
  const c = capture();
  c.send(1);
  c.tick(1000);
  c.send(2, 1, { started: 10 });
  assert.deepEqual(c.ids(), [1, 2]);
  c.send(2);
  assert.deepEqual(c.ids(), [1]);
  c.float();
  c.send(3, 1, { started: 20 });
  c.tick(1000);
  assert.deepEqual(c.ids(), [1, 2, 3]);
  c.send(3);
  c.send(4, 0);
  c.tick(10000);
  assert.deepEqual(c.ids(), []);
});

test("backlog speeds up without skipping or reordering", () => {
  const c = capture();
  for (let i = 1; i <= 6; i++) c.send(i, 31);
  for (const [duration, id] of [[1000,2],[2500,3],[2500,4],[5000,5],[5000,6]]) {
    c.tick(duration - 1);
    assert.equal(c.ids().at(-1), id - 1);
    c.tick(1);
    assert.equal(c.ids().at(-1), id);
  }
  assert.deepEqual(c.ids(), [4, 5, 6]);
});
