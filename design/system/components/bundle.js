/* @ds-bundle: {"format":4,"namespace":"Ithax","components":[{"name":"Button"},{"name":"Kbd"},{"name":"TextField"},{"name":"Checkbox"},{"name":"RadioGroup"},{"name":"SegmentedControl"},{"name":"SearchTrigger"},{"name":"LocationBar"},{"name":"NavItem"},{"name":"TreeItem"},{"name":"StatusDot"},{"name":"ProgressBar"},{"name":"Banner"},{"name":"Section"},{"name":"KeyValue"},{"name":"DataTable"},{"name":"KpiTile"},{"name":"SymbolCard"},{"name":"GraphCanvas"},{"name":"FileBox"},{"name":"SymbolChip"},{"name":"GraphEdge"},{"name":"CountPill"},{"name":"EdgeLegend"},{"name":"ZoomControl"},{"name":"CodeBlock"},{"name":"DiffBlock"},{"name":"NoteCard"},{"name":"CommandPalette"},{"name":"StatusLine"}]} */
(function () {
  'use strict';
  function h() { return window.React.createElement.apply(null, arguments); }
  function cx() { return Array.prototype.filter.call(arguments, Boolean).join(' '); }
  function omit(o, keys) { var r = {}; for (var k in o) { if (Object.prototype.hasOwnProperty.call(o, k) && keys.indexOf(k) < 0) r[k] = o[k]; } return r; }
  var uid = 0;
  function useId(prefix) { var R = window.React; var ref = R.useRef(null); if (ref.current === null) { uid += 1; ref.current = prefix + '-' + uid; } return ref.current; }

  function Kbd(p) { return h('kbd', { className: 'ix-kbd' }, p.children); }

  function Button(p) {
    var variant = p.variant || 'secondary';
    var rest = omit(p, ['variant', 'size', 'kbd', 'className', 'children']);
    return h('button', Object.assign({ type: 'button' }, rest, { className: cx('ix-btn', 'ix-btn-' + variant, p.size === 'sm' && 'ix-btn-sm', p.className) }),
      p.children, p.kbd ? h('span', { className: 'ix-btn-kbd', 'aria-hidden': 'true' }, p.kbd) : null);
  }

  function TextField(p) {
    var id = useId('ix-field');
    var rest = omit(p, ['label', 'help', 'mono', 'width', 'className']);
    return h('div', { className: 'ix-field' },
      p.label ? h('label', { className: 'ix-field-label', htmlFor: id }, p.label) : null,
      h('input', Object.assign({ id: id, type: 'text' }, rest, { className: cx('ix-input', p.mono && 'ix-mono', p.className), style: { width: p.width || 320 } })),
      p.help ? h('div', { className: 'ix-field-help' }, p.help) : null);
  }

  function Checkbox(p) {
    var rest = omit(p, ['label']);
    return h('label', { className: 'ix-check' }, h('input', Object.assign({ type: 'checkbox' }, rest)), h('span', null, p.label));
  }

  function RadioGroup(p) {
    var R = window.React;
    var st = R.useState(p.value);
    var name = useId('ix-radio');
    return h('fieldset', { className: 'ix-radios' },
      p.legend ? h('legend', null, p.legend) : null,
      (p.options || []).map(function (o) {
        return h('label', { key: o, className: 'ix-check' },
          h('input', { type: 'radio', name: name, checked: st[0] === o, onChange: function () { st[1](o); if (p.onChange) p.onChange(o); } }),
          h('span', null, o));
      }));
  }

  function SegmentedControl(p) {
    var R = window.React;
    var st = R.useState(p.value != null ? p.value : (p.items && p.items[0] && p.items[0].value));
    return h('div', { className: 'ix-seg', role: 'group', 'aria-label': p.label || 'View' },
      (p.items || []).map(function (it) {
        var on = st[0] === it.value;
        return h('button', { key: it.value, type: 'button', className: 'ix-seg-item', 'aria-pressed': on ? 'true' : 'false',
          onClick: function () { st[1](it.value); if (p.onChange) p.onChange(it.value); } },
          it.label, it.count != null ? h('span', { className: 'ix-seg-count' }, it.count) : null);
      }));
  }

  function SearchTrigger(p) {
    return h('button', { type: 'button', className: 'ix-search', style: { width: p.width || 340 }, onClick: p.onClick, 'aria-label': 'Open command palette' },
      h('span', null, p.placeholder || 'Go to symbol, file or command'), h(Kbd, null, p.shortcut || '⌘K'));
  }

  function LocationBar(p) {
    var crumbs = p.crumbs || [];
    return h('nav', { className: 'ix-loc', 'aria-label': 'Location' },
      h('button', { type: 'button', className: 'ix-loc-nav', 'aria-label': 'Back', onClick: p.onBack }, '←'),
      h('button', { type: 'button', className: 'ix-loc-nav', 'aria-label': 'Forward', onClick: p.onForward }, '→'),
      h('div', { className: 'ix-loc-crumbs' }, crumbs.map(function (c, i) {
        var last = i === crumbs.length - 1;
        return h('span', { key: i }, i ? h('span', { className: 'ix-loc-sep', 'aria-hidden': 'true' }, '/') : null,
          h('span', { className: last ? 'ix-loc-current' : null, 'aria-current': last ? 'location' : null }, c));
      })));
  }

  function NavItem(p) {
    return h('a', { href: p.href || '#', className: 'ix-nav', 'aria-current': p.active ? 'page' : null, onClick: p.onClick },
      h('span', null, p.label),
      p.count != null ? h('span', { className: cx('ix-nav-count', p.tone === 'fail' && 'ix-nav-count-fail') }, p.count) : null);
  }

  function TreeItem(p) {
    var kind = p.kind || 'symbol';
    var caret = kind === 'symbol' ? '' : (p.open ? '▾' : '▸');
    return h('div', { role: 'treeitem', tabIndex: 0, className: cx('ix-tree', kind !== 'symbol' && 'ix-tree-dir'), 'aria-selected': p.selected ? 'true' : 'false',
      'aria-expanded': kind === 'symbol' ? null : !!p.open, style: { paddingLeft: 10 + (p.depth || 0) * 14 }, onClick: p.onClick },
      h('span', { className: 'ix-tree-caret', 'aria-hidden': 'true' }, caret), p.name);
  }

  var STATUS_WORD = { pass: 'passed', fail: 'failed', warn: 'flaky', info: 'running', neutral: 'not run' };
  function StatusDot(p) {
    var s = p.status || 'neutral';
    return h('span', { className: cx('ix-status', (s === 'fail' || s === 'warn') && 'ix-status-' + s) },
      h('span', { className: 'ix-dot ix-dot-' + s, 'aria-hidden': 'true' }), p.label || STATUS_WORD[s]);
  }

  function ProgressBar(p) {
    var v = Math.max(0, Math.min(100, p.value || 0));
    return h('div', { className: 'ix-progress', style: { width: p.width || 280 } },
      (p.label || p.detail) ? h('div', { className: 'ix-progress-meta' }, h('span', null, p.label), h('span', null, p.detail)) : null,
      h('div', { className: 'ix-progress-track', role: 'progressbar', 'aria-valuemin': 0, 'aria-valuemax': 100, 'aria-valuenow': v, 'aria-label': p.label || 'Progress' },
        h('div', { className: 'ix-progress-fill', style: { width: v + '%' } })));
  }

  function Banner(p) {
    var tone = p.tone || 'info';
    var dot = tone === 'fail' ? 'fail' : (tone === 'warn' ? 'warn' : 'info');
    return h('div', { className: 'ix-banner ix-banner-' + tone, role: tone === 'fail' ? 'status' : null, style: { maxWidth: p.width || 360 } },
      h('span', { className: 'ix-dot ix-dot-' + dot, 'aria-hidden': 'true' }),
      h('span', { className: 'ix-banner-body' }, p.children),
      p.action ? h('button', { type: 'button', className: 'ix-link', onClick: p.onAction }, p.action) : null);
  }

  function Section(p) {
    var R = window.React;
    var st = R.useState(!!p.open);
    var id = useId('ix-section');
    return h('div', { className: 'ix-section' },
      h('button', { type: 'button', className: 'ix-section-head', 'aria-expanded': st[0] ? 'true' : 'false', 'aria-controls': id, onClick: function () { st[1](!st[0]); } },
        h('span', { className: 'ix-section-caret', 'aria-hidden': 'true' }, st[0] ? '▾' : '▸'),
        h('span', { className: 'ix-section-title' }, p.title),
        p.count != null ? h('span', { className: 'ix-section-count' }, p.count) : null),
      st[0] ? h('div', { id: id, className: 'ix-section-body' }, p.children) : null);
  }

  function KeyValue(p) {
    return h('div', { style: { width: p.width || 320 } }, (p.rows || []).map(function (r, i) {
      return h('div', { key: i, className: 'ix-kv-row' }, h('span', { className: 'ix-kv-key' }, r[0]), h('span', { className: 'ix-kv-val' }, r[1]));
    }));
  }

  function DataTable(p) {
    var cols = p.columns || [];
    return h('table', { className: 'ix-table' },
      h('thead', null, h('tr', null, cols.map(function (c) { return h('th', { key: c.key, className: c.align === 'right' ? 'ix-right' : null, style: c.width ? { width: c.width } : null }, c.label); }))),
      h('tbody', null, (p.rows || []).map(function (r, i) {
        return h('tr', { key: i, 'aria-selected': p.selected === i ? 'true' : null }, cols.map(function (c) {
          return h('td', { key: c.key, className: cx(c.align === 'right' && 'ix-right', c.mono && 'ix-mono') }, r[c.key]);
        }));
      })));
  }

  function KpiTile(p) {
    return h('div', { className: 'ix-kpi' }, h('div', { className: 'ix-kpi-label' }, p.label), h('div', { className: 'ix-kpi-value' }, p.value), p.sub ? h('div', { className: 'ix-kpi-sub' }, p.sub) : null);
  }

  function SymbolCard(p) {
    var state = p.state || 'plain';
    var dot = p.status ? h('span', { className: 'ix-dot ix-dot-' + p.status, 'aria-hidden': 'true' }) : null;
    return h('div', { className: cx('ix-node', state !== 'plain' && 'ix-node-' + state), style: p.width ? { width: p.width } : null },
      h('div', { className: 'ix-node-name' }, dot, p.name),
      p.meta ? h('div', { className: 'ix-node-meta' }, p.meta) : null,
      p.call ? h('div', { className: 'ix-node-meta ix-node-call' }, p.call) : null,
      p.role ? h('div', { className: cx('ix-node-role', (state === 'raise' || state === 'suspect') && 'ix-node-role-' + state) }, p.role) : null);
  }

  var KW = /\b(def|class|return|if|elif|else|for|in|while|import|from|as|with|try|except|raise|async|await|not|and|or|is|None|True|False|const|let|function|export)\b/g;
  function highlight(src) {
    var out = [], last = 0, m, i = 0;
    if (/^\s*("""|'''|#)/.test(src)) return [h('span', { key: 'c', className: 'ix-str' }, src)];
    KW.lastIndex = 0;
    while ((m = KW.exec(src))) {
      if (m.index > last) out.push(src.slice(last, m.index));
      out.push(h('span', { key: i++, className: 'ix-kw' }, m[0]));
      last = m.index + m[0].length;
    }
    if (last < src.length) out.push(src.slice(last));
    return out;
  }

  function CodeBlock(p) {
    var start = p.startLine || 1;
    return h('div', { className: 'ix-code', role: 'region', 'aria-label': p.label || 'Code' }, (p.lines || []).map(function (ln, i) {
      var l = typeof ln === 'string' ? { code: ln } : ln;
      return h('div', { key: i, className: cx('ix-code-line', l.highlight && 'ix-code-line-hl') },
        h('span', { className: 'ix-code-n' }, start + i),
        h('span', { className: 'ix-code-mark' + (l.cov ? ' ix-code-mark-' + l.cov : ''), 'aria-label': l.cov === 'pass' ? 'covered' : (l.cov === 'fail' ? 'on a failing path' : (l.cov === 'none' ? 'not covered' : null)) }),
        h('span', { className: 'ix-code-src' }, highlight(l.code || '')));
    }));
  }

  function DiffBlock(p) {
    return h('div', { className: 'ix-diff', role: 'region', 'aria-label': p.label || 'Diff' }, (p.lines || []).map(function (l, i) {
      var sign = l[0];
      return h('div', { key: i, className: cx('ix-diff-line', sign === '-' && 'ix-diff-del', sign === '+' && 'ix-diff-add') },
        h('span', { className: 'ix-diff-sign', 'aria-label': sign === '-' ? 'removed' : (sign === '+' ? 'added' : null) }, sign === ' ' ? '' : sign),
        h('span', { className: 'ix-diff-src' }, l[1]));
    }));
  }

  function NoteCard(p) {
    var review = p.status === 'needs review';
    return h('a', { href: p.href || '#', className: 'ix-card', 'aria-current': p.selected ? 'true' : null, style: { maxWidth: p.width || 680 } },
      h('div', { className: 'ix-note-head' }, h('span', { className: 'ix-note-anchor' }, p.anchor), p.location ? h('span', { className: 'ix-note-loc' }, p.location) : null),
      h('div', { className: 'ix-note-body' }, p.children),
      h('div', { className: 'ix-note-meta' }, h('span', null, [p.author, p.when].filter(Boolean).join(' · ')),
        review ? h(StatusDot, { status: 'warn', label: 'needs review · code changed' }) : (p.status ? h('span', null, p.status) : null)));
  }

  function CommandPalette(p) {
    var flat = 0;
    return h('div', { className: 'ix-palette', role: 'dialog', 'aria-label': 'Command palette' },
      h('div', { className: 'ix-palette-input' },
        h('input', { 'aria-label': 'Search symbols, files and commands', defaultValue: p.query || '', placeholder: 'Go to symbol, file or command' }),
        h(Kbd, null, 'Esc')),
      h('div', { className: 'ix-palette-list', role: 'listbox' }, (p.groups || []).map(function (g, gi) {
        return h('div', { key: gi, role: 'group', 'aria-label': g.title },
          h('div', { className: 'ix-palette-group' }, g.title),
          g.items.map(function (it, ii) {
            var idx = flat++;
            return h('div', { key: ii, role: 'option', className: 'ix-palette-item', 'aria-selected': idx === (p.selected || 0) ? 'true' : 'false' },
              h('span', { className: cx('ix-palette-label', it.mono && 'ix-mono') }, it.label),
              it.meta ? h('span', { className: 'ix-palette-meta' }, it.meta) : null,
              it.kbd ? h(Kbd, null, it.kbd) : null);
          }));
      })),
      h('div', { className: 'ix-palette-foot' },
        h('span', null, h(Kbd, null, '↑'), ' ', h(Kbd, null, '↓'), ' move'),
        h('span', null, h(Kbd, null, '⏎'), ' open'),
        h('span', null, h(Kbd, null, '#'), ' symbols only'),
        h('span', null, h(Kbd, null, '>'), ' commands only')));
  }

  function StatusLine(p) {
    return h('footer', { className: 'ix-statusline' },
      p.trail ? h('span', { className: 'ix-mono', style: { fontSize: '11.5px' } }, 'Trail: ' + p.trail.join(' › ')) : null,
      h('span', { className: 'ix-statusline-spacer' }),
      (p.items || []).map(function (t, i) { return h('span', { key: i }, t); }));
  }


  /* ---------------- Graph ---------------- */
  var KIND_TAG = { fn: 'fn', method: 'fn', 'class': 'class', 'const': 'const', 'var': 'var', attr: 'attr', test: 'test', lib: 'lib', file: '' };
  function pos(p) { return p.x != null ? { position: 'absolute', left: p.x, top: p.y } : null; }

  function SymbolChip(p) {
    var kind = p.kind || 'fn';
    var tag = KIND_TAG[kind];
    var style = Object.assign({ width: p.width || 200 }, pos(p) || {});
    var inner = [
      tag ? h('span', { key: 't', className: 'ix-chip-tag' }, tag) : null,
      p.status ? h('span', { key: 'd', className: 'ix-dot ix-dot-' + p.status, 'aria-hidden': 'true' }) : null,
      h('span', { key: 'n', className: 'ix-chip-name' }, p.name),
      p.meta ? h('span', { key: 'm', className: 'ix-chip-meta' }, p.meta) : null];
    var cls = cx('ix-chip', p.state && p.state !== 'plain' && 'ix-chip-' + p.state, kind === 'file' && 'ix-chip-file');
    if (p.onClick) return h('button', { type: 'button', className: cls, style: style, onClick: p.onClick, title: p.title }, inner);
    return h('div', { className: cls, style: style, title: p.title }, inner);
  }

  function FileBox(p) {
    var style = Object.assign({ width: p.width || 220, height: p.height || 120 }, pos(p) || {});
    return h('div', { className: cx('ix-filebox', p.library && 'ix-filebox-lib'), style: style, role: 'group', 'aria-label': p.label },
      h('div', { className: 'ix-filebox-head' }, h('span', { className: 'ix-mono' }, p.label), p.meta ? h('span', { className: 'ix-filebox-meta' }, p.meta) : null),
      p.children);
  }

  function CountPill(p) {
    var style = p.x != null ? { position: 'absolute', left: p.x, top: p.y, transform: 'translate(-50%, -50%)' } : null;
    return h('span', { className: 'ix-pill', style: style, title: p.title }, p.children);
  }

  function edgePath(e) {
    var a = e.from, b = e.to;
    if (e.arc != null) return 'M' + a[0] + ' ' + a[1] + ' C ' + (a[0] + e.arc) + ' ' + a[1] + ', ' + (b[0] + e.arc) + ' ' + b[1] + ', ' + b[0] + ' ' + b[1];
    var mx = (a[0] + b[0]) / 2;
    return 'M' + a[0] + ' ' + a[1] + ' C ' + mx + ' ' + a[1] + ', ' + mx + ' ' + b[1] + ', ' + b[0] + ' ' + b[1];
  }
  function edgeMid(e) {
    if (e.arc != null) return [e.from[0] + e.arc * 0.75, (e.from[1] + e.to[1]) / 2];
    return [(e.from[0] + e.to[0]) / 2, (e.from[1] + e.to[1]) / 2];
  }
  var EDGE_WORD = { call: 'calls', read: 'reads', test: 'is covered by', library: 'uses', inferred: 'probably calls' };

  function GraphEdge(p) {
    var kind = p.kind || 'call';
    var id = p.markerPrefix || 'ix';
    var marker = kind === 'read' ? 'url(#' + id + '-dot)' : (kind === 'test' ? null : 'url(#' + id + (p.selected ? '-arr-sel' : '-arr') + ')');
    var w = p.count ? Math.min(1 + p.count * 0.3, 3) : null;
    return h('path', { d: edgePath(p), className: cx('ix-edge', 'ix-edge-' + kind, p.selected && 'ix-edge-sel'), markerEnd: marker || undefined,
      style: w ? { strokeWidth: w } : undefined }, p.title ? h('title', null, p.title) : null);
  }

  function GraphMarkers(p) {
    var id = p.prefix || 'ix';
    function m(name, cls, shape) {
      return h('marker', { id: id + '-' + name, viewBox: '0 0 8 8', refX: shape === 'dot' ? 4 : 7, refY: 4, markerWidth: shape === 'dot' ? 6 : 7, markerHeight: shape === 'dot' ? 6 : 7,
        markerUnits: 'userSpaceOnUse', orient: 'auto-start-reverse' },
        shape === 'dot' ? h('circle', { cx: 4, cy: 4, r: 3, className: cls }) : h('path', { d: 'M0 0 L8 4 L0 8 z', className: cls }));
    }
    return h('defs', null, m('arr', 'ix-mk', 'arr'), m('arr-sel', 'ix-mk-sel', 'arr'), m('dot', 'ix-mk-read', 'dot'));
  }

  function GraphCanvas(p) {
    var prefix = useId('ix-g');
    var edges = p.edges || [];
    var pills = [];
    edges.forEach(function (e, i) {
      var mid = edgeMid(e);
      if (e.count) pills.push(h(CountPill, { key: 'c' + i, x: mid[0], y: mid[1], title: e.title }, e.count));
      if (e.kind === 'inferred') pills.push(h(CountPill, { key: 'q' + i, x: mid[0], y: mid[1], title: e.title || 'Inferred, not confirmed' }, '?'));
    });
    return h('div', { className: 'ix-graph', style: { width: p.width, height: p.height }, role: 'img', 'aria-label': p.label || 'Code graph' },
      p.boxes,
      h('svg', { width: p.width, height: p.height, className: 'ix-graph-edges', 'aria-hidden': 'true' },
        h(GraphMarkers, { prefix: prefix }),
        edges.map(function (e, i) { return h(GraphEdge, Object.assign({ key: i, markerPrefix: prefix }, e)); })),
      pills, p.children);
  }

  function EdgeLegend(p) {
    var prefix = useId('ix-lg');
    var rows = [['call', 'calls · arrow points to the function being called'], ['read', 'reads or writes a value'], ['test', 'covered by a test'],
      ['inferred', 'inferred, not confirmed · marked ?'], ['library', 'uses a library']];
    return h('div', { className: 'ix-legend' },
      rows.map(function (r) {
        return h('div', { key: r[0], className: 'ix-legend-row' },
          h('svg', { width: 36, height: 10, 'aria-hidden': 'true' }, h(GraphMarkers, { prefix: prefix + r[0] }),
            h(GraphEdge, { kind: r[0], from: [2, 5], to: [r[0] === 'read' ? 30 : 32, 5], markerPrefix: prefix + r[0] })),
          h('span', null, r[1]));
      }),
      h('div', { className: 'ix-legend-row' }, h('span', { style: { width: 36, display: 'flex', justifyContent: 'center' } }, h(CountPill, null, '5')), h('span', null, 'number of calls between two files')),
      h('div', { className: 'ix-legend-row' }, h('span', { className: 'ix-chip-tag', style: { width: 36, textAlign: 'center' } }, 'fn'), h('span', null, 'kind: fn, class, const, var, attr, test')));
  }

  var LEVELS = [['project', 'Project'], ['file', 'File'], ['function', 'Function']];
  function ZoomControl(p) {
    var R = window.React;
    var st = R.useState(p.level || 'function');
    var i = LEVELS.map(function (l) { return l[0]; }).indexOf(st[0]);
    function go(v) { st[1](v); if (p.onChange) p.onChange(v); }
    return h('div', { className: 'ix-zoom' },
      h('button', { type: 'button', className: 'ix-zoom-btn', 'aria-label': 'Zoom out one level', disabled: i === 0, onClick: function () { go(LEVELS[Math.max(0, i - 1)][0]); } }, '−'),
      h('button', { type: 'button', className: 'ix-zoom-btn', 'aria-label': 'Zoom in one level', disabled: i === 2, onClick: function () { go(LEVELS[Math.min(2, i + 1)][0]); } }, '+'),
      h('div', { className: 'ix-seg', role: 'group', 'aria-label': 'Zoom level' }, LEVELS.map(function (l) {
        return h('button', { key: l[0], type: 'button', className: 'ix-seg-item', 'aria-pressed': st[0] === l[0] ? 'true' : 'false', onClick: function () { go(l[0]); } }, l[1]);
      })));
  }

  var api = { Button: Button, Kbd: Kbd, TextField: TextField, Checkbox: Checkbox, RadioGroup: RadioGroup, SegmentedControl: SegmentedControl,
    SearchTrigger: SearchTrigger, LocationBar: LocationBar, NavItem: NavItem, TreeItem: TreeItem, StatusDot: StatusDot, ProgressBar: ProgressBar,
    Banner: Banner, Section: Section, KeyValue: KeyValue, DataTable: DataTable, KpiTile: KpiTile, SymbolCard: SymbolCard, CodeBlock: CodeBlock,
    DiffBlock: DiffBlock, NoteCard: NoteCard, CommandPalette: CommandPalette, StatusLine: StatusLine,
    GraphCanvas: GraphCanvas, FileBox: FileBox, SymbolChip: SymbolChip, GraphEdge: GraphEdge, GraphMarkers: GraphMarkers, CountPill: CountPill, EdgeLegend: EdgeLegend, ZoomControl: ZoomControl };
  window.Ithax = Object.assign(window.Ithax || {}, api);
})();
