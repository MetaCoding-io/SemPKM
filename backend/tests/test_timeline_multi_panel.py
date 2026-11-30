"""Tests for multi-panel Timeline listener isolation and DOM-disconnect cleanup.

Verifies via Node execution against frontend/static/js/timeline.js that:
- Side-by-side Timeline dockview panels register independent per-container
  listeners (no module-global _commandHandler / _scopeHandler stomping).
- sempkm:command-executed refreshes all mounted panels independently.
- sempkm:scope-changed skips only the emitting source panel and updates siblings.
- SemPKM.registerCleanup cleans up only the closed panel's listeners.
- MutationObserver + detached-node checks clean up listeners when a panel is
  removed from the DOM without explicit htmx cleanup, and disconnect the
  observer once all panels are removed.
- Re-initializing the same containerId replaces only its own listeners.
"""

import json
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TIMELINE_JS = REPO_ROOT / "frontend" / "static" / "js" / "timeline.js"


def _run_node(script: str) -> None:
    proc = subprocess.run(
        ["node", "-e", script],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"


def _harness_prefix() -> str:
    return f"""
    const assert = require('assert');
    const fs = require('fs');

    const listeners = new Map();
    const cleanupRegistry = {{}};
    const ganttInstances = [];
    const fetchCalls = [];
    const observers = [];
    const nodes = new Map();

    function makePanel(id, panelId) {{
      const panelNode = {{ id: panelId }};
      const el = {{
        id,
        innerHTML: '',
        clientHeight: 400,
        isConnected: true,
        parentNode: {{ nodeType: 1 }},
        classList: {{
          _set: new Set(),
          add(c) {{ this._set.add(c); }},
          remove(c) {{ this._set.delete(c); }},
          contains(c) {{ return this._set.has(c); }},
        }},
        querySelector: () => null,
        querySelectorAll: () => [],
        closest: (sel) => (sel === '.dv-panel' ? panelNode : null),
      }};
      nodes.set(id, el);
      return el;
    }}

    function detachPanel(id) {{
      const el = nodes.get(id);
      if (el) el.isConnected = false;
      nodes.delete(id);
    }}

    function listenerCount(type) {{
      return (listeners.get(type) || []).length;
    }}

    function dispatchDoc(type, eventObj) {{
      const list = (listeners.get(type) || []).slice();
      for (const fn of list) {{
        fn(eventObj || {{}});
      }}
    }}

    global.document = {{
      body: {{ nodeType: 1 }},
      head: {{ appendChild: () => {{}} }},
      getElementById: (id) => nodes.get(id) || null,
      createElement: () => ({{ setAttribute: () => {{}} }}),
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener: (type, fn) => {{
        if (!listeners.has(type)) listeners.set(type, []);
        listeners.get(type).push(fn);
      }},
      removeEventListener: (type, fn) => {{
        const list = listeners.get(type);
        if (!list) return;
        const idx = list.indexOf(fn);
        if (idx !== -1) list.splice(idx, 1);
      }},
      dispatchEvent: (evt) => dispatchDoc(evt.type, evt),
    }};

    global.window = {{
      SemPKM: {{
        openTab: () => {{}},
        refreshRightPane: () => {{}},
        registerCleanup: (id, fn) => {{
          if (!cleanupRegistry[id]) cleanupRegistry[id] = [];
          cleanupRegistry[id].push(fn);
        }},
        runCleanup: (id) => {{
          const fns = cleanupRegistry[id] || [];
          delete cleanupRegistry[id];
          for (const fn of fns) fn();
        }},
      }},
    }};

    global.apiFetch = async (url) => {{
      fetchCalls.push(url);
      if (url.includes('panel=a')) {{
        return {{
          ok: true,
          json: async () => ({{
            tasks: [{{ id: 'urn:task:a', name: 'Task A', start: '2026-11-01', end: '2026-11-02', progress: 0 }}],
          }}),
        }};
      }}
      return {{
        ok: true,
        json: async () => ({{
          tasks: [{{ id: 'urn:task:b', name: 'Task B', start: '2026-11-03', end: '2026-11-04', progress: 0 }}],
        }}),
      }};
    }};
    global.window.SemPKM.apiFetch = global.apiFetch;

    global.Gantt = function (selector, tasks, opts) {{
      const inst = {{
        selector,
        initialTasks: tasks,
        refreshes: [],
        opts,
        refresh(nextTasks) {{
          this.refreshes.push(nextTasks);
        }},
        hide_popup() {{}},
      }};
      ganttInstances.push(inst);
      return inst;
    }};

    global.MutationObserver = function (cb) {{
      const obs = {{
        cb,
        observed: null,
        disconnected: false,
        observe(target, opts) {{
          this.observed = {{ target, opts }};
        }},
        disconnect() {{
          this.disconnected = true;
        }},
        trigger() {{
          this.cb([]);
        }},
      }};
      observers.push(obs);
      return obs;
    }};

    eval(fs.readFileSync({json.dumps(str(TIMELINE_JS))}, 'utf8'));
    """


def test_timeline_js_has_no_module_global_handler_singletons():
    """timeline.js must not use module-global _commandHandler / _scopeHandler."""
    src = TIMELINE_JS.read_text(encoding="utf-8")
    assert "var _commandHandler" not in src
    assert "var _scopeHandler" not in src


def test_side_by_side_panels_refresh_independently_and_respect_scope():
    """Two mounted timelines both refresh on command-executed and filter scope-changed."""
    script = _harness_prefix() + """
    (async () => {
      makePanel('tl-a', 'dv-panel-a');
      makePanel('tl-b', 'dv-panel-b');

      window.SemPKM.initTimeline('tl-a', '/browser/views/generic/timeline/data?panel=a');
      window.SemPKM.initTimeline('tl-b', '/browser/views/generic/timeline/data?panel=b');
      await new Promise((r) => setTimeout(r, 30));

      assert.strictEqual(ganttInstances.length, 2, 'Both panels should instantiate Gantt');
      assert.strictEqual(listenerCount('sempkm:command-executed'), 2, 'Each panel registers its own command listener');
      assert.strictEqual(listenerCount('sempkm:scope-changed'), 2, 'Each panel registers its own scope listener');

      // Both panels refresh when a command executes
      dispatchDoc('sempkm:command-executed');
      await new Promise((r) => setTimeout(r, 30));

      assert.strictEqual(ganttInstances[0].refreshes.length, 1, 'Panel A refreshed');
      assert.strictEqual(ganttInstances[1].refreshes.length, 1, 'Panel B refreshed');
      assert.strictEqual(ganttInstances[0].refreshes[0][0].id, 'urn:task:a');
      assert.strictEqual(ganttInstances[1].refreshes[0][0].id, 'urn:task:b');

      // Scope change originating from dv-panel-a should skip Panel A and update Panel B
      fetchCalls.length = 0;
      dispatchDoc('sempkm:scope-changed', {
        detail: { sourcePanel: 'dv-panel-a', scopeQuery: 'urn:scope:q1' },
      });
      await new Promise((r) => setTimeout(r, 30));

      assert.strictEqual(ganttInstances[0].refreshes.length, 1, 'Source Panel A did not self-refresh');
      assert.strictEqual(ganttInstances[1].refreshes.length, 2, 'Sibling Panel B refreshed on scope change');
      assert(
        fetchCalls.some((u) => u.includes('panel=b') && u.includes('scope_query=urn%3Ascope%3Aq1')),
        'Panel B fetched with scope_query'
      );
      assert(
        !fetchCalls.some((u) => u.includes('panel=a')),
        'Panel A was not re-fetched'
      );

      // Subsequent command-executed keeps Panel B on its scoped URL and Panel A on its own URL
      fetchCalls.length = 0;
      dispatchDoc('sempkm:command-executed');
      await new Promise((r) => setTimeout(r, 30));

      assert(fetchCalls.some((u) => u === '/browser/views/generic/timeline/data?panel=a'));
      assert(fetchCalls.some((u) => u === '/browser/views/generic/timeline/data?panel=b&scope_query=urn%3Ascope%3Aq1'));
    })().catch((err) => { console.error(err); process.exit(1); });
    """
    _run_node(script)


def test_cleanup_registry_isolates_closed_panel():
    """Closing Panel A via runCleanup leaves Panel B listeners active."""
    script = _harness_prefix() + """
    (async () => {
      makePanel('tl-a', 'dv-panel-a');
      makePanel('tl-b', 'dv-panel-b');

      window.SemPKM.initTimeline('tl-a', '/browser/views/generic/timeline/data?panel=a');
      window.SemPKM.initTimeline('tl-b', '/browser/views/generic/timeline/data?panel=b');
      await new Promise((r) => setTimeout(r, 30));

      assert.strictEqual(listenerCount('sempkm:command-executed'), 2);
      assert.strictEqual(listenerCount('sempkm:scope-changed'), 2);
      assert.strictEqual(listenerCount('click'), 2);
      assert.strictEqual(listenerCount('keydown'), 2);

      // Close Panel A only
      window.SemPKM.runCleanup('tl-a');
      detachPanel('tl-a');

      assert.strictEqual(listenerCount('sempkm:command-executed'), 1);
      assert.strictEqual(listenerCount('sempkm:scope-changed'), 1);
      assert.strictEqual(listenerCount('click'), 1);
      assert.strictEqual(listenerCount('keydown'), 1);

      fetchCalls.length = 0;
      dispatchDoc('sempkm:command-executed');
      await new Promise((r) => setTimeout(r, 30));

      assert.strictEqual(ganttInstances[0].refreshes.length, 0, 'Closed Panel A must not refresh');
      assert.strictEqual(ganttInstances[1].refreshes.length, 1, 'Open Panel B must still refresh');
      assert.deepStrictEqual(fetchCalls, ['/browser/views/generic/timeline/data?panel=b']);
    })().catch((err) => { console.error(err); process.exit(1); });
    """
    _run_node(script)


def test_mutation_observer_cleans_up_detached_panel_without_htmx_cleanup():
    """Detaching a panel from DOM triggers MutationObserver cleanup and disconnects when empty."""
    script = _harness_prefix() + """
    (async () => {
      makePanel('tl-a', 'dv-panel-a');
      makePanel('tl-b', 'dv-panel-b');

      window.SemPKM.initTimeline('tl-a', '/browser/views/generic/timeline/data?panel=a');
      window.SemPKM.initTimeline('tl-b', '/browser/views/generic/timeline/data?panel=b');
      await new Promise((r) => setTimeout(r, 30));

      assert.strictEqual(observers.length, 1, 'Shared MutationObserver created');
      assert.strictEqual(observers[0].disconnected, false);

      // Detach Panel A directly without calling runCleanup
      detachPanel('tl-a');
      observers[0].trigger();

      assert.strictEqual(listenerCount('sempkm:command-executed'), 1);
      assert.strictEqual(listenerCount('sempkm:scope-changed'), 1);
      assert.strictEqual(listenerCount('click'), 1);
      assert.strictEqual(listenerCount('keydown'), 1);
      assert.strictEqual(observers[0].disconnected, false, 'Observer remains active while Panel B exists');

      // Detach Panel B as well
      detachPanel('tl-b');
      observers[0].trigger();

      assert.strictEqual(listenerCount('sempkm:command-executed'), 0);
      assert.strictEqual(listenerCount('sempkm:scope-changed'), 0);
      assert.strictEqual(listenerCount('click'), 0);
      assert.strictEqual(listenerCount('keydown'), 0);
      assert.strictEqual(observers[0].disconnected, true, 'Observer disconnects when last panel is removed');
    })().catch((err) => { console.error(err); process.exit(1); });
    """
    _run_node(script)


def test_detached_handler_self_cleans_and_reinit_replaces_only_target_panel():
    """Detached panels self-clean on next event; reinit replaces only that container's listeners."""
    script = _harness_prefix() + """
    (async () => {
      // Disable MutationObserver to exercise handler-level detached-node guard
      delete global.MutationObserver;

      makePanel('tl-a', 'dv-panel-a');
      makePanel('tl-b', 'dv-panel-b');

      window.SemPKM.initTimeline('tl-a', '/browser/views/generic/timeline/data?panel=a');
      window.SemPKM.initTimeline('tl-b', '/browser/views/generic/timeline/data?panel=b');
      await new Promise((r) => setTimeout(r, 30));

      // Re-init Panel A only — must not leak duplicate listeners or remove Panel B
      window.SemPKM.initTimeline('tl-a', '/browser/views/generic/timeline/data?panel=a&v=2');
      await new Promise((r) => setTimeout(r, 30));

      assert.strictEqual(listenerCount('sempkm:command-executed'), 2);
      assert.strictEqual(listenerCount('sempkm:scope-changed'), 2);

      // Detach Panel A and dispatch command-executed — A self-cleans without fetching
      detachPanel('tl-a');
      fetchCalls.length = 0;
      dispatchDoc('sempkm:command-executed');
      await new Promise((r) => setTimeout(r, 30));

      assert.strictEqual(listenerCount('sempkm:command-executed'), 1);
      assert.deepStrictEqual(fetchCalls, ['/browser/views/generic/timeline/data?panel=b']);
    })().catch((err) => { console.error(err); process.exit(1); });
    """
    _run_node(script)
