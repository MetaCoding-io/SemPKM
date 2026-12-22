/**
 * SemPKM Frontend Build Script
 *
 * Vendors all CDN dependencies, bundles them into logical groups,
 * minifies all app JS/CSS, content-hashes everything, and produces
 * a manifest.json mapping logical names to hashed filenames.
 *
 * Decisions: D267 (esbuild), D268 (npm vendor strategy),
 *            D269 (.gz pre-compression), D272 (chartjs lazy)
 *
 * Usage: cd frontend && npm ci && node build.js
 */

const esbuild = require('esbuild');
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const { execSync } = require('child_process');

const DIST = path.join(__dirname, 'dist');
const STATIC = path.join(__dirname, 'static');
const NODE_MODULES = path.join(__dirname, 'node_modules');

/** Compute first 8 hex chars of SHA-256 of a buffer */
function contentHash(buf) {
  return crypto.createHash('sha256').update(buf).digest('hex').slice(0, 8);
}

/** Write a file to dist/ with content hash in the name, return the filename */
function writeHashed(logicalBase, ext, content, suffix = '') {
  const buf = Buffer.isBuffer(content) ? content : Buffer.from(content);
  const hash = contentHash(buf);
  const filename = `${logicalBase}-${hash}${suffix}${ext}`;
  fs.writeFileSync(path.join(DIST, filename), buf);
  return filename;
}

/** Read a file from node_modules */
function readVendor(relPath) {
  return fs.readFileSync(path.join(NODE_MODULES, relPath), 'utf8');
}

async function build() {
  const startTime = Date.now();
  const manifest = {};

  // Ensure dist/ exists in-place (preserving directory inode for Docker bind mounts)
  fs.mkdirSync(DIST, { recursive: true });

  console.log('Building SemPKM frontend assets...\n');

  // =========================================================================
  // 1. CORE VENDOR JS BUNDLE — lean shell-boot dependencies only
  //    Heavy domain libraries (cytoscape/dagre/fcose, highlight.js, driver.js)
  //    are split into dedicated lazy bundles below and loaded on demand via
  //    window.SemPKM.lazyLoad.
  // =========================================================================
  console.log('1. Building core-vendor JS bundle...');

  const coreVendorJsSources = [
    // htmx (IIFE, registers window.htmx)
    'htmx.org/dist/htmx.min.js',
    // marked UMD (registers window.marked)
    'marked/lib/marked.umd.js',
    // marked-highlight UMD
    'marked-highlight/lib/index.umd.js',
    // DOMPurify (UMD, registers window.DOMPurify)
    'dompurify/dist/purify.min.js',
    // lucide UMD (registers window.lucide)
    'lucide/dist/umd/lucide.min.js',
  ];

  let coreVendorConcat = '';
  for (const src of coreVendorJsSources) {
    const code = readVendor(src);
    coreVendorConcat += `/* ${src} */\n${code}\n;\n`;
  }

  // Minify with keepNames for htmx compatibility
  const coreVendorMinified = await esbuild.transform(coreVendorConcat, {
    minify: true,
    keepNames: true,
    target: 'es2020',
  });

  const coreVendorJsFile = writeHashed('core-vendor', '.min.js', coreVendorMinified.code);
  manifest['core-vendor.js'] = coreVendorJsFile;
  // Backward-compatible alias for legacy templates (e.g. errors/403.html)
  manifest['vendor.js'] = coreVendorJsFile;
  console.log(`   ${coreVendorJsFile} (${(Buffer.byteLength(coreVendorMinified.code) / 1024).toFixed(0)}KB)`);

  // =========================================================================
  // 1b. LAZY VENDOR-GRAPH BUNDLE — cytoscape + fcose + dagre
  // =========================================================================
  console.log('1b. Building lazy vendor-graph JS bundle...');

  const graphVendorSources = [
    // cytoscape (UMD, registers window.cytoscape)
    'cytoscape/dist/cytoscape.min.js',
    // cytoscape layout plugins — must load after cytoscape
    'layout-base/layout-base.js',
    'cose-base/cose-base.js',
    'cytoscape-fcose/cytoscape-fcose.js',
    // dagre + cytoscape-dagre — must load after cytoscape
    'dagre/dist/dagre.min.js',
    'cytoscape-dagre/cytoscape-dagre.js',
  ];

  let graphVendorConcat = '';
  for (const src of graphVendorSources) {
    const code = readVendor(src);
    graphVendorConcat += `/* ${src} */\n${code}\n;\n`;
  }

  const graphVendorMinified = await esbuild.transform(graphVendorConcat, {
    minify: true,
    target: 'es2020',
  });

  const graphVendorJsFile = writeHashed('vendor-graph', '.min.js', graphVendorMinified.code);
  manifest['vendor-graph.js'] = graphVendorJsFile;
  console.log(`   ${graphVendorJsFile} (${(Buffer.byteLength(graphVendorMinified.code) / 1024).toFixed(0)}KB)`);

  // =========================================================================
  // 1b2. LAZY VENDOR-GRAPH-3D BUNDLE — 3d-force-graph + three-spritetext + three
  // =========================================================================
  console.log('1b2. Building lazy vendor-graph-3d JS bundle...');

  const graph3dResult = await esbuild.build({
    entryPoints: [path.join(__dirname, 'src', 'vendor-graph-3d-entry.js')],
    bundle: true,
    format: 'iife',
    minify: true,
    write: false,
    platform: 'browser',
    target: 'es2020',
    nodePaths: [NODE_MODULES],
  });
  const graph3dCode = graph3dResult.outputFiles[0].text;
  const graph3dVendorJsFile = writeHashed('vendor-graph-3d', '.min.js', graph3dCode);
  manifest['vendor-graph-3d.js'] = graph3dVendorJsFile;
  console.log(`   ${graph3dVendorJsFile} (${(Buffer.byteLength(graph3dCode) / 1024).toFixed(0)}KB)`);

  // =========================================================================
  // 1b3. LAZY VENDOR-SENTRY BUNDLES — optional error reporting (+ session replay)
  //      Fetched by static/js/sentry.js only when SENTRY_DSN is configured.
  // =========================================================================
  console.log('1b3. Building lazy vendor-sentry JS bundles...');

  for (const name of ['vendor-sentry', 'vendor-sentry-replay']) {
    const sentryResult = await esbuild.build({
      entryPoints: [path.join(__dirname, 'src', `${name}-entry.js`)],
      bundle: true,
      format: 'iife',
      minify: true,
      write: false,
      platform: 'browser',
      target: 'es2020',
      nodePaths: [NODE_MODULES],
    });
    const sentryCode = sentryResult.outputFiles[0].text;
    const sentryFile = writeHashed(name, '.min.js', sentryCode);
    manifest[`${name}.js`] = sentryFile;
    console.log(`   ${sentryFile} (${(Buffer.byteLength(sentryCode) / 1024).toFixed(0)}KB)`);
  }

  // =========================================================================
  // 1c. LAZY VENDOR-HIGHLIGHT BUNDLE — highlight.js (window.hljs)
  // =========================================================================
  console.log('1c. Building lazy vendor-highlight JS bundle...');

  const hljsEntryContent = `
    var hljs = require('highlight.js/lib/common');
    if (typeof window !== 'undefined') { window.hljs = hljs; }
  `;
  const hljsTmpEntry = path.join(DIST, '_hljs_entry.js');
  fs.writeFileSync(hljsTmpEntry, hljsEntryContent);

  const hljsResult = await esbuild.build({
    entryPoints: [hljsTmpEntry],
    bundle: true,
    format: 'iife',
    minify: true,
    write: false,
    platform: 'browser',
    target: 'es2020',
    nodePaths: [NODE_MODULES],
  });
  fs.unlinkSync(hljsTmpEntry);
  const hljsCode = hljsResult.outputFiles[0].text;

  const highlightVendorJsFile = writeHashed('vendor-highlight', '.min.js', hljsCode);
  manifest['vendor-highlight.js'] = highlightVendorJsFile;
  console.log(`   ${highlightVendorJsFile} (${(Buffer.byteLength(hljsCode) / 1024).toFixed(0)}KB)`);

  // =========================================================================
  // 1d. LAZY VENDOR-TOUR BUNDLES — driver.js JS + CSS
  // =========================================================================
  console.log('1d. Building lazy vendor-tour JS/CSS bundles...');

  const driverJs = readVendor('driver.js/dist/driver.js.iife.js');
  const driverJsMinified = await esbuild.transform(driverJs, {
    minify: true,
    target: 'es2020',
  });
  const tourVendorJsFile = writeHashed('vendor-tour', '.min.js', driverJsMinified.code);
  manifest['vendor-tour.js'] = tourVendorJsFile;
  console.log(`   ${tourVendorJsFile} (${(Buffer.byteLength(driverJsMinified.code) / 1024).toFixed(0)}KB)`);

  const driverCss = readVendor('driver.js/dist/driver.css');
  const vendorCssMinified = await esbuild.transform(driverCss, {
    minify: true,
    loader: 'css',
  });
  const tourVendorCssFile = writeHashed('vendor-tour', '.min.css', vendorCssMinified.code);
  manifest['vendor-tour.css'] = tourVendorCssFile;
  // Backward-compatible alias for templates referencing vendor.css
  manifest['vendor.css'] = tourVendorCssFile;
  console.log(`   ${tourVendorCssFile}`);

  // =========================================================================
  // 3. WORKSPACE-VENDOR JS — dockview-core
  // =========================================================================
  console.log('3. Building workspace-vendor bundles...');

  const dockviewJs = readVendor('dockview-core/dist/dockview-core.min.js');
  const wsVendorJsFile = writeHashed('workspace-vendor', '.min.js', dockviewJs);
  manifest['workspace-vendor.js'] = wsVendorJsFile;
  console.log(`   ${wsVendorJsFile}`);

  // =========================================================================
  // 4. WORKSPACE-VENDOR CSS — dockview-sempkm-bridge CSS
  //    (dockview-core 8.x injects its own core styles via dockview-core.min.js)
  // =========================================================================
  const bridgeCss = fs.readFileSync(
    path.join(STATIC, 'css', 'dockview-sempkm-bridge.css'), 'utf8'
  );
  const wsVendorCssMinified = await esbuild.transform(bridgeCss, {
    minify: true,
    loader: 'css',
  });
  const wsVendorCssFile = writeHashed('workspace-vendor', '.min.css', wsVendorCssMinified.code);
  manifest['workspace-vendor.css'] = wsVendorCssFile;
  console.log(`   ${wsVendorCssFile}`);

  // =========================================================================
  // 5a. GRIDSTACK BUNDLES — UMD JS + minified CSS
  // =========================================================================
  console.log('4a. Building gridstack bundles...');

  const gridstackJs = readVendor('gridstack/dist/gridstack-all.js');
  const gridstackJsMinified = await esbuild.transform(gridstackJs, {
    minify: true,
    target: 'es2020',
  });
  const gridstackJsFile = writeHashed('gridstack', '.min.js', gridstackJsMinified.code);
  manifest['gridstack.js'] = gridstackJsFile;
  console.log(`   ${gridstackJsFile}`);

  const gridstackCss = readVendor('gridstack/dist/gridstack.min.css');
  const gridstackCssMinified = await esbuild.transform(gridstackCss, {
    minify: true,
    loader: 'css',
  });
  const gridstackCssFile = writeHashed('gridstack', '.min.css', gridstackCssMinified.code);
  manifest['gridstack.css'] = gridstackCssFile;
  console.log(`   ${gridstackCssFile}`);

  // =========================================================================
  // 5b. FULLCALENDAR 7 BUNDLES — Temporal polyfill + FullCalendar all/global
  //     + classic theme JS & CSS
  // =========================================================================
  console.log('4b. Building fullcalendar bundles...');

  const temporalGlobal = readVendor('temporal-polyfill/global.js');
  const fullcalendarAllGlobal = readVendor('fullcalendar/all/global.js');
  const fullcalendarThemeGlobal = readVendor('fullcalendar/themes/classic/global.js');
  const fullcalendarConcat =
    `/* temporal-polyfill */\nif (typeof globalThis.Temporal === 'undefined') {\n${temporalGlobal}\n}\n;\n` +
    `/* fullcalendar/all/global.js */\n${fullcalendarAllGlobal}\n;\n` +
    `/* fullcalendar/themes/classic/global.js */\n${fullcalendarThemeGlobal}\n;\n`;
  const fullcalendarJsMinified = await esbuild.transform(fullcalendarConcat, {
    minify: true,
    target: 'es2020',
  });
  const fullcalendarJsFile = writeHashed('fullcalendar', '.min.js', fullcalendarJsMinified.code);
  manifest['fullcalendar.js'] = fullcalendarJsFile;
  console.log(`   ${fullcalendarJsFile} (${(Buffer.byteLength(fullcalendarJsMinified.code) / 1024).toFixed(0)}KB)`);

  const fcSkeletonCss = readVendor('fullcalendar/skeleton.css');
  const fcThemeCss = readVendor('fullcalendar/themes/classic/theme.css');
  const fcPaletteCss = readVendor('fullcalendar/themes/classic/palette.css');
  const fcCssMinified = await esbuild.transform(`${fcSkeletonCss}\n${fcThemeCss}\n${fcPaletteCss}`, {
    minify: true,
    loader: 'css',
  });
  const fullcalendarCssFile = writeHashed('fullcalendar', '.min.css', fcCssMinified.code);
  manifest['fullcalendar.css'] = fullcalendarCssFile;
  console.log(`   ${fullcalendarCssFile}`);

  // =========================================================================
  // 5c. LEAFLET + MARKERCLUSTER BUNDLES — UMD JS concat + CSS concat
  // =========================================================================
  console.log('4c. Building leaflet bundles...');

  const leafletJsSrc = readVendor('leaflet/dist/leaflet.js');
  const clusterJsSrc = readVendor('leaflet.markercluster/dist/leaflet.markercluster.js');
  const leafletJsConcat = `/* leaflet */\n${leafletJsSrc}\n;\n/* leaflet.markercluster */\n${clusterJsSrc}\n;\n`;
  const leafletJsMinified = await esbuild.transform(leafletJsConcat, {
    minify: true,
    target: 'es2020',
  });
  const leafletJsFile = writeHashed('leaflet', '.min.js', leafletJsMinified.code);
  manifest['leaflet.js'] = leafletJsFile;
  console.log(`   ${leafletJsFile}`);

  const leafletCssSrc = readVendor('leaflet/dist/leaflet.css');
  const clusterCssSrc = readVendor('leaflet.markercluster/dist/MarkerCluster.css');
  const clusterDefaultCssSrc = readVendor('leaflet.markercluster/dist/MarkerCluster.Default.css');
  const leafletCssConcat = `${leafletCssSrc}\n${clusterCssSrc}\n${clusterDefaultCssSrc}`;
  const leafletCssMinified = await esbuild.transform(leafletCssConcat, {
    minify: true,
    loader: 'css',
  });
  const leafletCssFile = writeHashed('leaflet', '.min.css', leafletCssMinified.code);
  manifest['leaflet.css'] = leafletCssFile;
  console.log(`   ${leafletCssFile}`);

  // =========================================================================
  // 5d. FRAPPE-GANTT BUNDLES — UMD JS + CSS
  // =========================================================================
  console.log('4d. Building frappe-gantt bundles...');

  const frappeGanttJs = readVendor('frappe-gantt/dist/frappe-gantt.umd.js');
  const frappeGanttJsMinified = await esbuild.transform(frappeGanttJs, {
    minify: true,
    target: 'es2020',
  });
  const frappeGanttJsFile = writeHashed('frappe-gantt', '.min.js', frappeGanttJsMinified.code);
  manifest['frappe-gantt.js'] = frappeGanttJsFile;
  console.log(`   ${frappeGanttJsFile}`);

  const frappeGanttCss = readVendor('frappe-gantt/dist/frappe-gantt.css');
  const frappeGanttCssMinified = await esbuild.transform(frappeGanttCss, {
    minify: true,
    loader: 'css',
  });
  const frappeGanttCssFile = writeHashed('frappe-gantt', '.min.css', frappeGanttCssMinified.code);
  manifest['frappe-gantt.css'] = frappeGanttCssFile;
  console.log(`   ${frappeGanttCssFile}`);

  // =========================================================================
  // 5e. CODEMIRROR BUNDLES — ESM, bundled via esbuild with shared CM6 core
  //     codemirror-core.js holds @codemirror/{state,view,language,autocomplete,
  //     commands,search,lint}, @lezer/{common,highlight,lr}, and codemirror once.
  //     Language bundles (markdown, sparql) reference window.CM_Core.packages
  //     so @codemirror/state remains a single instance and ~400KB+ is deduplicated.
  // =========================================================================
  console.log('4e. Building CodeMirror bundles (shared core + language packs)...');

  const CM_CORE_PACKAGES = new Set([
    '@codemirror/state',
    '@codemirror/view',
    '@codemirror/language',
    '@codemirror/autocomplete',
    '@codemirror/commands',
    '@codemirror/search',
    '@codemirror/lint',
    '@lezer/common',
    '@lezer/highlight',
    '@lezer/lr',
    'codemirror',
  ]);

  const cmCoreExternalPlugin = {
    name: 'sempkm-cm-core-external',
    setup(build) {
      build.onResolve({ filter: /^(@codemirror\/|@lezer\/|codemirror$)/ }, (args) => {
        if (CM_CORE_PACKAGES.has(args.path)) {
          return { path: args.path, namespace: 'cm-core-shim' };
        }
        return null;
      });
      build.onLoad({ filter: /.*/, namespace: 'cm-core-shim' }, (args) => {
        return {
          contents: `module.exports = window.CM_Core.packages[${JSON.stringify(args.path)}];`,
          loader: 'js',
        };
      });
    },
  };

  // Shared CodeMirror 6 core bundle — IIFE, exposes window.CM_Core
  const cmCoreResult = await esbuild.build({
    entryPoints: [path.join(__dirname, 'src', 'codemirror-core-entry.js')],
    bundle: true,
    format: 'iife',
    globalName: 'CM_Core',
    minify: true,
    write: false,
    platform: 'browser',
    target: 'es2020',
    nodePaths: [NODE_MODULES],
  });
  const cmCoreCode = cmCoreResult.outputFiles[0].text;
  const cmCoreFile = writeHashed('codemirror-core', '.min.js', cmCoreCode);
  manifest['codemirror-core.js'] = cmCoreFile;
  console.log(`   ${cmCoreFile} (${(Buffer.byteLength(cmCoreCode) / 1024).toFixed(0)}KB)`);

  // CodeMirror Markdown bundle — IIFE, exposes window.CM_Markdown
  const cmMarkdownResult = await esbuild.build({
    entryPoints: [path.join(__dirname, 'src', 'codemirror-markdown-entry.js')],
    bundle: true,
    format: 'iife',
    globalName: 'CM_Markdown',
    minify: true,
    write: false,
    platform: 'browser',
    target: 'es2020',
    nodePaths: [NODE_MODULES],
    plugins: [cmCoreExternalPlugin],
  });
  const cmMarkdownCode = cmMarkdownResult.outputFiles[0].text;
  const cmMarkdownFile = writeHashed('codemirror-markdown', '.min.js', cmMarkdownCode);
  manifest['codemirror-markdown.js'] = cmMarkdownFile;
  console.log(`   ${cmMarkdownFile} (${(Buffer.byteLength(cmMarkdownCode) / 1024).toFixed(0)}KB)`);

  // CodeMirror SPARQL bundle — IIFE, exposes window.CM_Sparql
  const cmSparqlResult = await esbuild.build({
    entryPoints: [path.join(__dirname, 'src', 'codemirror-sparql-entry.js')],
    bundle: true,
    format: 'iife',
    globalName: 'CM_Sparql',
    minify: true,
    write: false,
    platform: 'browser',
    target: 'es2020',
    nodePaths: [NODE_MODULES],
    plugins: [cmCoreExternalPlugin],
  });
  const cmSparqlCode = cmSparqlResult.outputFiles[0].text;
  const cmSparqlFile = writeHashed('codemirror-sparql', '.min.js', cmSparqlCode);
  manifest['codemirror-sparql.js'] = cmSparqlFile;
  console.log(`   ${cmSparqlFile} (${(Buffer.byteLength(cmSparqlCode) / 1024).toFixed(0)}KB)`);

  // =========================================================================
  // 5. CHART.JS BUNDLE — UMD, just minify and hash
  // =========================================================================
  console.log('5. Building chart.js bundle...');

  const chartJs = readVendor('chart.js/dist/chart.umd.js');
  const chartJsMinified = await esbuild.transform(chartJs, {
    minify: true,
    target: 'es2020',
  });
  const chartJsFile = writeHashed('chartjs', '.min.js', chartJsMinified.code);
  manifest['chartjs.js'] = chartJsFile;
  console.log(`   ${chartJsFile}`);

  // =========================================================================
  // 7. HIGHLIGHT.JS THEME CSS — separate files, dynamically loaded by theme.js
  // =========================================================================
  console.log('6. Building highlight.js theme CSS...');

  const hljsGithubCss = fs.readFileSync(
    path.join(NODE_MODULES, 'highlight.js/styles/github.min.css')
  );
  const hljsGithubFile = writeHashed('hljs-github', '.css', hljsGithubCss);
  manifest['hljs-github.css'] = hljsGithubFile;
  console.log(`   ${hljsGithubFile}`);

  const hljsGithubDarkCss = fs.readFileSync(
    path.join(NODE_MODULES, 'highlight.js/styles/github-dark.min.css')
  );
  const hljsGithubDarkFile = writeHashed('hljs-github-dark', '.css', hljsGithubDarkCss);
  manifest['hljs-github-dark.css'] = hljsGithubDarkFile;
  console.log(`   ${hljsGithubDarkFile}`);

  // =========================================================================
  // 8. APP JS — each file individually minified with content hash
  // =========================================================================
  console.log('7. Building app JS files...');

  const jsDir = path.join(STATIC, 'js');
  const jsFiles = fs.readdirSync(jsDir).filter(f => f.endsWith('.js')).sort();
  const canvasModulesDir = path.join(jsDir, 'canvas');
  const CANVAS_MODULE_ORDER = [
    'canvas-state.js',
    'canvas-viewport.js',
    'canvas-edges.js',
    'canvas-nodes.js',
    'canvas-embeds.js',
    'canvas-lod.js',
    'canvas-frames.js',
    'canvas-mindmap.js',
    'canvas-promote.js',
    'canvas-convo.js',
    'canvas-interop.js',
    'canvas-craft.js',
    'canvas-vocab.js',
    'canvas-lens.js',
    'canvas-formalize.js',
    'canvas-sources-ai.js',
    'canvas-engine.js',
  ];

  for (const file of jsFiles) {
    let src = fs.readFileSync(path.join(jsDir, file), 'utf8');

    // Bundle modular canvas/ helpers ahead of canvas.js so production builds
    // serve a single minified content-hashed canvas-<hash>.min.js while dev
    // mode loads /js/canvas/*.js seamlessly.
    if (file === 'canvas.js' && fs.existsSync(canvasModulesDir)) {
      const present = fs.readdirSync(canvasModulesDir).filter(f => f.endsWith('.js')).sort();
      const ordered = [
        ...CANVAS_MODULE_ORDER.filter(f => present.includes(f)),
        ...present.filter(f => !CANVAS_MODULE_ORDER.includes(f)),
      ];
      let bundleParts = '';
      for (const modFile of ordered) {
        const modSrc = fs.readFileSync(path.join(canvasModulesDir, modFile), 'utf8');
        bundleParts += `/* canvas/${modFile} */\n${modSrc}\n;\n`;
      }
      src = `${bundleParts}/* canvas.js */\n${src}`;
    }

    const result = await esbuild.transform(src, {
      minify: true,
      target: 'esnext',
      loader: 'js',
    });
    const baseName = file.replace('.js', '');
    const outFile = writeHashed(baseName, '.min.js', result.code);
    manifest[file] = outFile;
    console.log(`   ${file} → ${outFile}`);
  }

  // =========================================================================
  // 9. APP CSS — each file individually minified with content hash
  //    (except dockview-sempkm-bridge.css which is in workspace-vendor bundle)
  // =========================================================================
  console.log('8. Building app CSS files...');

  const cssDir = path.join(STATIC, 'css');
  const cssFiles = fs.readdirSync(cssDir)
    .filter(f => f.endsWith('.css') && f !== 'dockview-sempkm-bridge.css')
    .sort();

  for (const file of cssFiles) {
    const src = fs.readFileSync(path.join(cssDir, file), 'utf8');
    const result = await esbuild.transform(src, {
      minify: true,
      loader: 'css',
    });
    const baseName = file.replace('.css', '');
    const outFile = writeHashed(baseName, '.min.css', result.code);
    manifest[file] = outFile;
    console.log(`   ${file} → ${outFile}`);
  }

  // =========================================================================
  // 10. WRITE MANIFEST
  // =========================================================================
  // =========================================================================
  // 10a. STABLE-NAMED COPIES — for static HTML files that can't use manifest
  // =========================================================================
  console.log('\n9. Creating stable-named copies for static HTML...');

  // vendor.min.js — used by frontend/static/index.html (dev console)
  fs.copyFileSync(
    path.join(DIST, manifest['vendor.js']),
    path.join(DIST, 'vendor.min.js')
  );
  console.log('   vendor.min.js');

  // =========================================================================
  // 10b. ATOMIC MANIFEST SWAP — write temp then rename so live readers never
  //      see a partial manifest or missing referenced asset
  // =========================================================================
  console.log('9a. Writing manifest.json...');

  const manifestJson = JSON.stringify(manifest, null, 2);
  const manifestTmp = path.join(DIST, '.manifest.json.tmp');
  fs.writeFileSync(manifestTmp, manifestJson);
  fs.renameSync(manifestTmp, path.join(DIST, 'manifest.json'));
  console.log(`   ${Object.keys(manifest).length} entries`);

  // =========================================================================
  // 11. GENERATE .gz PRE-COMPRESSED SIBLINGS (D269) & PRUNE STALE ASSETS
  // =========================================================================
  console.log('10. Generating .gz pre-compressed files...');

  const currentOutputs = new Set([
    ...Object.values(manifest),
    'vendor.min.js',
    'manifest.json',
  ]);

  let gzCount = 0;
  for (const file of currentOutputs) {
    const filePath = path.join(DIST, file);
    if (fs.existsSync(filePath)) {
      execSync(`gzip -f -k -9 "${filePath}"`);
      gzCount++;
    }
  }
  console.log(`   ${gzCount} .gz files created`);

  // Prune stale hashed files left over from prior builds while keeping dist/ inode intact
  const keepFiles = new Set();
  for (const file of currentOutputs) {
    keepFiles.add(file);
    keepFiles.add(`${file}.gz`);
  }
  for (const existing of fs.readdirSync(DIST)) {
    if (!keepFiles.has(existing)) {
      fs.rmSync(path.join(DIST, existing), { recursive: true, force: true });
    }
  }

  // =========================================================================
  // DONE
  // =========================================================================
  const elapsed = ((Date.now() - startTime) / 1000).toFixed(1);
  const totalFiles = fs.readdirSync(DIST).length;
  console.log(`\n✓ Build complete in ${elapsed}s — ${totalFiles} files in dist/`);
  console.log(`  Manifest: ${Object.keys(manifest).length} entries`);
}

build().catch(err => {
  console.error('Build failed:', err);
  process.exit(1);
});
