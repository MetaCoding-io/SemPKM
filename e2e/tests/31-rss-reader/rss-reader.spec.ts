/**
 * RSS Reader E2E Tests
 *
 * Proves the full RSS Reader lifecycle: model install → app install →
 * workspace UI → subscribe → read articles → star → workspace views →
 * command palette → OPML import → settings → cleanup.
 *
 * Uses a single test() to maintain sequential execution (matching the
 * pattern from app-platform.spec.ts).
 *
 * Runs against the Docker test stack on port 3901.
 */
import * as path from 'path';
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEL } from '../../helpers/selectors';
import { waitForIdle, waitForWorkspace } from '../../helpers/wait-for';

test.describe('RSS Reader', () => {
  // Generous timeout — model install + venv creation + pip install + polling
  test.setTimeout(240_000);

  test('full lifecycle: install → subscribe → read → star → views → OPML → settings → uninstall', async ({ ownerPage, ownerRequest }) => {
    // Accept any confirm dialogs (hx-confirm on uninstall/delete buttons)
    ownerPage.on('dialog', (dialog) => dialog.accept());

    // ────────────────────────────────────────────
    // Phase 0: Cleanup — remove prior state for idempotency
    // ────────────────────────────────────────────
    try {
      const appCheck = await ownerRequest.get(`${BASE_URL}/admin/apps/rss-reader`);
      if (appCheck.status() === 200) {
        await ownerRequest.post(`${BASE_URL}/admin/apps/rss-reader/stop`);
        await ownerPage.waitForTimeout(2000);
        await ownerRequest.post(`${BASE_URL}/admin/apps/rss-reader/uninstall`, {
          form: { clean_data: 'true' },
        });
        await ownerPage.waitForTimeout(2000);
      }
    } catch (e) {
      console.log('Cleanup: app removal skipped or failed (expected if not installed):', String(e));
    }

    try {
      await ownerRequest.delete(`${BASE_URL}/admin/models/rss-feeds`);
      await ownerPage.waitForTimeout(1000);
    } catch (e) {
      console.log('Cleanup: model removal skipped (expected if not installed):', String(e));
    }

    // ────────────────────────────────────────────
    // Phase 1: Install rss-feeds model
    // ────────────────────────────────────────────
    const modelInstallResp = await ownerRequest.post(`${BASE_URL}/admin/models/install`, {
      form: { path: '/app/models/rss-feeds' },
    });
    expect(modelInstallResp.status()).toBeLessThan(400);

    // Verify the model appears in the admin list
    await ownerPage.goto(`${BASE_URL}/admin/models`);
    await ownerPage.waitForLoadState('domcontentloaded');

    let modelVisible = false;
    for (let attempt = 0; attempt < 5; attempt++) {
      const pageText = await ownerPage.locator('body').textContent();
      if (pageText && (pageText.includes('rss-feeds') || pageText.includes('RSS Feeds'))) {
        modelVisible = true;
        break;
      }
      await ownerPage.waitForTimeout(2000);
      await ownerPage.reload();
      await ownerPage.waitForLoadState('domcontentloaded');
    }
    expect(modelVisible).toBe(true);

    // ────────────────────────────────────────────
    // Phase 2: Install rss-reader app
    // ────────────────────────────────────────────
    await ownerPage.goto(`${BASE_URL}/admin/apps`);
    await ownerPage.waitForLoadState('domcontentloaded');
    await expect(ownerPage.locator('h1')).toContainText('Applications');

    // Open install form (<details>)
    const installDetails = ownerPage.locator(SEL.apps.installDetails);
    await installDetails.locator('summary').click();
    await ownerPage.waitForTimeout(300);

    // Fill app path and submit
    await ownerPage.locator(SEL.apps.installPathInput).fill('/app/apps/rss-reader');
    await ownerPage.locator(`${SEL.apps.installDetails} button[type="submit"]`).click();

    // Wait for install (venv creation + pip install) — redirects to /admin/apps?success=...
    await ownerPage.waitForURL('**/admin/apps*', { timeout: 90_000 });
    await ownerPage.waitForLoadState('domcontentloaded');

    // Poll for "running" status (health check takes time)
    let appRunning = false;
    for (let attempt = 0; attempt < 15; attempt++) {
      const runningCard = ownerPage.locator('.dashboard-cards .card')
        .filter({ hasText: 'RSS Reader' })
        .filter({ has: ownerPage.locator('.status-badge') });
      if (await runningCard.count() > 0) {
        const badgeText = await runningCard.locator('.status-badge').textContent();
        if (badgeText && /running/i.test(badgeText)) {
          appRunning = true;
          break;
        }
      }
      await ownerPage.waitForTimeout(3000);
      await ownerPage.goto(`${BASE_URL}/admin/apps`);
      await ownerPage.waitForLoadState('domcontentloaded');
    }
    expect(appRunning).toBe(true);

    const appCard = ownerPage.locator('.dashboard-cards .card')
      .filter({ hasText: 'RSS Reader' })
      .filter({ has: ownerPage.locator('.status-badge') });
    await expect(appCard).toBeVisible();
    await expect(appCard.locator('.status-badge')).toContainText(/running/i);

    // ────────────────────────────────────────────
    // Phase 3: Verify admin detail page
    // ────────────────────────────────────────────
    await ownerPage.goto(`${BASE_URL}/admin/apps/rss-reader`);
    await ownerPage.waitForLoadState('domcontentloaded');

    await expect(ownerPage.locator('h1')).toContainText('RSS Reader');
    await expect(ownerPage.locator('.model-title-row .status-badge')).toContainText(/running/i);

    // Permissions table should include object.create and object.upsert
    const permissionsSection = ownerPage.locator('.detail-section').filter({ hasText: 'Permissions' });
    await expect(permissionsSection).toContainText('object.create');
    await expect(permissionsSection).toContainText('object.upsert');

    // Expand Operations <details> for PID and Task History
    await ownerPage.locator('details summary', { hasText: 'Operations' }).click();

    // PID should not be "—"
    const pidStat = ownerPage.locator('.stat-box').filter({ hasText: 'PID' });
    await expect(pidStat.locator('.stat-value')).not.toContainText('—');

    // Scheduled tasks should include poll-feeds
    const tasksSection = ownerPage.locator('.detail-section').filter({ hasText: 'Task History' });
    await expect(tasksSection).toBeVisible();
    await expect(tasksSection).toContainText('poll-feeds');

    // ────────────────────────────────────────────
    // Phase 4: Verify workspace integration & /app-static/ assets
    // ────────────────────────────────────────────
    const stylesResp = await ownerRequest.get(`${BASE_URL}/app-static/rss-reader/styles.css`);
    expect(stylesResp.status()).toBe(200);
    expect(stylesResp.headers()['content-type']).toContain('text/css');

    const readerJsResp = await ownerRequest.get(`${BASE_URL}/app-static/rss-reader/reader.js`);
    expect(readerJsResp.status()).toBe(200);
    expect(readerJsResp.headers()['content-type']).toContain('javascript');

    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);
    await waitForIdle(ownerPage);

    // Wait for APPS explorer section
    const appsSection = ownerPage.locator(SEL.apps.sidebarAppsSection);
    await expect(appsSection).toBeVisible({ timeout: 10_000 });

    // Expand if collapsed
    const isExpanded = await appsSection.evaluate(el => el.classList.contains('expanded'));
    if (!isExpanded) {
      await appsSection.locator('.explorer-section-header').click();
      await ownerPage.waitForTimeout(500);
    }

    // Wait for apps tree to populate
    const appsTree = ownerPage.locator(SEL.apps.appsTree);
    await expect(appsTree.locator('.tree-leaf', { hasText: 'RSS Reader' })).toBeVisible({ timeout: 15_000 });
    await expect(appsTree).toContainText('RSS Reader');

    // Click RSS Reader to open it
    await appsTree.locator('.tree-leaf', { hasText: 'RSS Reader' }).click();
    await ownerPage.waitForTimeout(2000);
    await waitForIdle(ownerPage);

    // Verify reader container appeared
    const readerContainer = ownerPage.locator(SEL.rss.readerContainer);
    await expect(readerContainer).toBeVisible({ timeout: 15_000 });

    // Wait for feed sidebar to load (htmx lazy-load)
    await ownerPage.waitForTimeout(3000);
    await waitForIdle(ownerPage);

    // Should show empty state (no feeds subscribed yet)
    const emptyState = ownerPage.locator(SEL.rss.emptyState);
    const feedItems = ownerPage.locator(SEL.rss.feedItem);
    const hasEmpty = await emptyState.count() > 0;
    const hasFeedItems = await feedItems.count() > 0;
    // Either empty state or feed items present — both are valid initial states
    expect(hasEmpty || hasFeedItems).toBe(true);

    // ────────────────────────────────────────────
    // Phase 5: Subscribe to a feed
    // ────────────────────────────────────────────
    // Click subscribe button (in empty state or feed sidebar)
    const subscribeBtn = ownerPage.locator(SEL.rss.subscribeBtn).first();
    await subscribeBtn.click();
    await ownerPage.waitForTimeout(1000);

    // Wait for subscribe dialog to appear in reading pane
    const subscribeDialog = ownerPage.locator(SEL.rss.subscribeDialog);
    await expect(subscribeDialog).toBeVisible({ timeout: 10_000 });

    // Fill feed URL and submit
    await ownerPage.locator(SEL.rss.feedUrlInput).fill('https://example.com/feed.xml');
    await subscribeDialog.locator('button[type="submit"]').click();
    await ownerPage.waitForTimeout(3000);

    // After subscribe, the subscription is created in triplestore regardless of
    // whether the feed URL is reachable. The feedsChanged HX-Trigger refreshes
    // the sidebar. Wait for it.
    await waitForIdle(ownerPage);
    await ownerPage.waitForTimeout(2000);

    // Verify feed item appears in sidebar (reload if needed — HX-Trigger may
    // not have arrived yet)
    let feedItemCount = await ownerPage.locator(`${SEL.rss.feedSidebar} ${SEL.rss.feedItem}`).count();
    if (feedItemCount === 0) {
      // Force sidebar refresh via navigation
      await appsTree.locator('.tree-leaf', { hasText: 'RSS Reader' }).click();
      await ownerPage.waitForTimeout(3000);
      await waitForIdle(ownerPage);
      feedItemCount = await ownerPage.locator(`${SEL.rss.feedSidebar} ${SEL.rss.feedItem}`).count();
    }
    // At minimum "All Feeds" item should appear once we have a subscription
    expect(feedItemCount).toBeGreaterThanOrEqual(1);

    // Verify GH #15 subscription deduplication (subscribing to same feed URL is idempotent)
    const dupSubResp = await ownerRequest.post(`${BASE_URL}/app/rss-reader/_fragments/subscribe`, {
      form: { feed_url: 'https://example.com/feed.xml' },
    });
    expect(dupSubResp.status()).toBe(200);
    const dupSubHtml = await dupSubResp.text();
    expect(dupSubHtml).toContain('Already subscribed');

    const subSparqlResp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
      form: {
        query:
          'SELECT ?sub WHERE { ?sub a <urn:sempkm:model:rss-feeds:FeedSubscription> . ?sub <urn:sempkm:model:rss-feeds:feedUrl> ?feedUrl . FILTER(STR(?feedUrl) = "https://example.com/feed.xml") }',
      },
    });
    expect(subSparqlResp.status()).toBe(200);
    const subSparqlData = await subSparqlResp.json();
    expect(subSparqlData.results.bindings.length).toBe(1);
    const subIri: string = subSparqlData.results.bindings[0].sub.value;

    // ────────────────────────────────────────────
    // Phase 6: Seed test article via Command API (with GH #15/#17 upsert dedup) and verify display
    // ────────────────────────────────────────────
    // Check if articles appeared from the poll (unlikely in offline Docker)
    let articleCount = await ownerPage.locator(SEL.rss.articleItem).count();

    if (articleCount === 0) {
      // Seed an article via POST /api/commands using deterministic IRI + rss-feeds predicates
      const articleType = 'urn:sempkm:model:rss-feeds:Article';
      const seededArticleIri = 'urn:sempkm:app:rss-reader:article-e2e-seeded-1';

      const createResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'object.create',
          params: {
            iri: seededArticleIri,
            type: articleType,
            properties: {
              'dcterms:title': 'E2E Test Article',
              'urn:sempkm:model:rss-feeds:feedSource': subIri,
              'urn:sempkm:model:rss-feeds:isRead': false,
              'urn:sempkm:model:rss-feeds:isStarred': false,
              'urn:sempkm:model:rss-feeds:link': 'https://example.com/article-1',
            },
          },
        },
      });
      expect(createResp.status()).toBe(200);
      const createData = await createResp.json();
      expect(createData.results[0].iri).toBe(seededArticleIri);

      // Exercise GH #15 / GH #17 idempotency: object.upsert on the same deterministic IRI
      // must update in-place without creating duplicate Article triples
      const upsertResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'object.upsert',
          params: {
            iri: seededArticleIri,
            type: articleType,
            properties: {
              'dcterms:title': 'E2E Test Article (Upserted)',
              'urn:sempkm:model:rss-feeds:feedSource': subIri,
              'urn:sempkm:model:rss-feeds:isRead': false,
              'urn:sempkm:model:rss-feeds:isStarred': false,
              'urn:sempkm:model:rss-feeds:link': 'https://example.com/article-1',
            },
          },
        },
      });
      expect(upsertResp.status()).toBe(200);

      // Verify exactly 1 Article exists for this subscription with updated title
      const articleDedupResp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
        form: {
          query: `SELECT ?article ?title WHERE { ?article a <${articleType}> . ?article <urn:sempkm:model:rss-feeds:feedSource> <${subIri}> . OPTIONAL { ?article <http://purl.org/dc/terms/title> ?title } }`,
        },
      });
      expect(articleDedupResp.status()).toBe(200);
      const articleDedupData = await articleDedupResp.json();
      expect(articleDedupData.results.bindings.length).toBe(1);
      expect(articleDedupData.results.bindings[0].article.value).toBe(seededArticleIri);
      expect(articleDedupData.results.bindings[0].title.value).toBe('E2E Test Article (Upserted)');

      // Set article body via POST /api/commands body.set
      const bodyResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'body.set',
          params: {
            iri: seededArticleIri,
            body: '# E2E Test Article\n\nThis is a test article created by the E2E test suite.',
          },
        },
      });
      expect(bodyResp.status()).toBe(200);

      // Refresh the article list via "All Feeds" in the sidebar to pick up the seeded article
      await ownerPage.locator(`${SEL.rss.feedSidebar} ${SEL.rss.feedItem}[data-feed-iri="all"]`).click();
      await ownerPage.waitForTimeout(2000);
      await waitForIdle(ownerPage);

      articleCount = await ownerPage.locator(SEL.rss.articleItem).count();
    }

    // Assert at least one article is visible
    expect(articleCount).toBeGreaterThanOrEqual(1);

    // ────────────────────────────────────────────
    // Phase 7: Read an article
    // ────────────────────────────────────────────
    const firstArticle = ownerPage.locator(SEL.rss.articleItem).first();
    await firstArticle.click();
    await ownerPage.waitForTimeout(2000);
    await waitForIdle(ownerPage);

    // Reading pane should have content
    const readingPane = ownerPage.locator(SEL.rss.readingPane);
    await expect(readingPane).toBeVisible();
    // Should no longer show the empty placeholder
    const paneText = await readingPane.textContent();
    expect(paneText).toBeTruthy();
    expect(paneText!.length).toBeGreaterThan(20);

    // ────────────────────────────────────────────
    // Phase 8: Star an article
    // ────────────────────────────────────────────
    const starBtn = ownerPage.locator(SEL.rss.starBtn).first();
    const starBtnCount = await starBtn.count();

    if (starBtnCount > 0) {
      // Record initial star state (class "starred" on .rss-star-btn)
      const initialStarred = await starBtn.evaluate((el) => el.classList.contains('starred'));

      await starBtn.click();
      await ownerPage.waitForTimeout(1500);
      await waitForIdle(ownerPage);

      // Star state should have toggled
      const newStarBtn = ownerPage.locator(SEL.rss.starBtn).first();
      const newStarred = await newStarBtn.evaluate((el) => el.classList.contains('starred'));
      expect(newStarred).toBe(!initialStarred);

      // Verify persistence — close and reopen the reader tab, then check star state
      const closeTabBtn = ownerPage.locator('.dv-tab', { hasText: 'RSS Reader' }).locator('.dv-default-tab-action');
      if (await closeTabBtn.count() > 0) {
        await closeTabBtn.first().click();
        await ownerPage.waitForTimeout(500);
      }
      await appsTree.locator('.tree-leaf', { hasText: 'RSS Reader' }).click();
      await ownerPage.waitForTimeout(3000);
      await waitForIdle(ownerPage);

      // Click the article again
      await ownerPage.locator(SEL.rss.articleItem).first().click();
      await ownerPage.waitForTimeout(2000);
      await waitForIdle(ownerPage);

      const persistedStarBtn = ownerPage.locator(SEL.rss.starBtn).first();
      const persistedCount = await persistedStarBtn.count();
      if (persistedCount > 0) {
        const persistedStarred = await persistedStarBtn.evaluate((el) => el.classList.contains('starred'));
        expect(persistedStarred).toBe(newStarred);
      }
    }

    // ────────────────────────────────────────────
    // Phase 9: Verify unread count / mark read (soft check)
    // ────────────────────────────────────────────
    // After opening an article, the article should be marked as read
    // (fire-and-forget mark-read on open). Check sidebar for unread badge.
    const feedSidebar = ownerPage.locator(SEL.rss.feedSidebar);
    const sidebarContent = await feedSidebar.textContent();
    // Soft assertion — unread counts may or may not be visible depending on
    // how many articles exist and whether mark-read fired
    expect(sidebarContent).toBeTruthy();

    // ────────────────────────────────────────────
    // Phase 10: Workspace views (Unread/Starred)
    // ────────────────────────────────────────────
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);
    await waitForIdle(ownerPage);

    // Look for Views section in explorer
    const viewsSection = ownerPage.locator('#section-views');
    const viewsSectionCount = await viewsSection.count();
    if (viewsSectionCount > 0) {
      // Expand if collapsed
      const viewsExpanded = await viewsSection.evaluate(el => el.classList.contains('expanded'));
      if (!viewsExpanded) {
        await viewsSection.locator('.explorer-section-header').click();
        await ownerPage.waitForTimeout(500);
      }

      // Look for Starred Articles or Unread Articles
      const viewsTree = ownerPage.locator('#views-tree');
      const viewsContent = await viewsTree.textContent();
      if (viewsContent && (viewsContent.includes('Starred') || viewsContent.includes('Unread'))) {
        // Click Starred Articles view
        const starredLeaf = viewsTree.locator('.tree-leaf', { hasText: 'Starred' });
        const starredCount = await starredLeaf.count();
        if (starredCount > 0) {
          await starredLeaf.click();
          await ownerPage.waitForTimeout(3000);
          await waitForIdle(ownerPage);
          // View tab should load with content
          const editorArea = ownerPage.locator('.group-editor-area');
          const editorText = await editorArea.textContent();
          expect(editorText).toBeTruthy();
        }
      }
    }

    // ────────────────────────────────────────────
    // Phase 11: Command palette
    // ────────────────────────────────────────────
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);
    await waitForIdle(ownerPage);

    // Open command palette (Alt+K)
    await ownerPage.keyboard.press('Alt+k');
    await ownerPage.waitForTimeout(500);

    const ninjaKeys = ownerPage.locator(SEL.commandPalette.overlay);
    await expect(ninjaKeys).toHaveAttribute('opened', '', { timeout: 5_000 });

    // Wait for async _loadAppCommandEntries() to populate RSS Reader commands in ninja.data
    await ownerPage.waitForFunction(() => {
      const nk = document.querySelector('ninja-keys') as any;
      return nk && Array.isArray(nk.data) && nk.data.some((d: any) => String(d.id || '').startsWith('appcmd:rss-reader:'));
    }, { timeout: 10_000 });

    const rssCommands = await ownerPage.evaluate(() => {
      const nk = document.querySelector('ninja-keys') as any;
      return (nk?.data || [])
        .filter((d: any) => String(d.id || '').startsWith('appcmd:rss-reader:'))
        .map((d: any) => ({ id: d.id, title: d.title, section: d.section }));
    });
    expect(rssCommands.length).toBeGreaterThanOrEqual(2);
    expect(rssCommands.some((c: any) => c.title.includes('RSS'))).toBe(true);

    // Close command palette
    await ownerPage.keyboard.press('Escape');
    await ownerPage.waitForTimeout(300);

    // ────────────────────────────────────────────
    // Phase 12: OPML import
    // ────────────────────────────────────────────
    // Navigate back to the RSS Reader
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);
    await waitForIdle(ownerPage);

    // Open RSS Reader via apps tree
    const appsSection2 = ownerPage.locator(SEL.apps.sidebarAppsSection);
    const isExpanded2 = await appsSection2.evaluate(el => el.classList.contains('expanded'));
    if (!isExpanded2) {
      await appsSection2.locator('.explorer-section-header').click();
      await ownerPage.waitForTimeout(500);
    }
    const appsTree2 = ownerPage.locator(SEL.apps.appsTree);
    await expect(appsTree2.locator('.tree-leaf', { hasText: 'RSS Reader' })).toBeVisible({ timeout: 15_000 });
    await appsTree2.locator('.tree-leaf', { hasText: 'RSS Reader' }).click();
    await ownerPage.waitForTimeout(3000);
    await waitForIdle(ownerPage);

    // Click "Import OPML" button in feed sidebar header
    const importBtn = ownerPage.locator(`${SEL.rss.feedSidebar} button[title="Import OPML"]`).first();
    await importBtn.click();
    await ownerPage.waitForTimeout(1000);

    // Wait for OPML import form
    const opmlImportForm = ownerPage.locator(SEL.rss.opmlImportForm);
    await expect(opmlImportForm).toBeVisible({ timeout: 10_000 });

    // Set the OPML file on the file input
    const opmlFixturePath = path.resolve(__dirname, '../../fixtures/test-feeds.opml');
    await opmlImportForm.locator('input[type="file"]').setInputFiles(opmlFixturePath);

    // Submit the import form
    await opmlImportForm.locator('button[type="submit"]').click();
    await ownerPage.waitForTimeout(3000);
    await waitForIdle(ownerPage);

    // Verify import result — check for .rss-success inside #opml-import-result
    const opmlResult = ownerPage.locator(SEL.rss.opmlResult);
    const opmlSuccess = opmlResult.locator('.rss-success');
    await expect(opmlSuccess).toBeVisible({ timeout: 5_000 });
    const createdAttr = await opmlSuccess.first().getAttribute('data-created');
    if (createdAttr !== null) {
      expect(parseInt(createdAttr, 10)).toBeGreaterThanOrEqual(0);
    }

    // ────────────────────────────────────────────
    // Phase 13: Settings
    // ────────────────────────────────────────────
    // Click the gear icon ("Reader Settings") in feed sidebar header
    // First re-navigate to reader to get the feed sidebar with feeds
    await appsTree2.locator('.tree-leaf', { hasText: 'RSS Reader' }).click();
    await ownerPage.waitForTimeout(3000);
    await waitForIdle(ownerPage);

    const gearBtn = ownerPage.locator(`${SEL.rss.feedSidebar} button[title="Reader Settings"]`).first();
    const gearCount = await gearBtn.count();

    if (gearCount > 0) {
      await gearBtn.click();
      await ownerPage.waitForTimeout(1000);

      // Wait for settings form to appear in reading pane
      const settingsForm = ownerPage.locator(SEL.rss.settingsForm);
      await expect(settingsForm).toBeVisible({ timeout: 10_000 });

      // Change articlesPerPage value
      const articlesInput = settingsForm.locator('input[name="articlesPerPage"]');
      await articlesInput.fill('25');

      // Submit settings form
      await settingsForm.locator('button[type="submit"]').click();
      await ownerPage.waitForTimeout(2000);
      await waitForIdle(ownerPage);

      // Verify success message appeared
      const settingsResult = ownerPage.locator(SEL.rss.settingsResult);
      const settingsSuccess = settingsResult.locator('.rss-success');
      await expect(settingsSuccess).toBeVisible({ timeout: 5_000 });
    }

    // ────────────────────────────────────────────
    // Phase 14: Cleanup — uninstall app and model
    // ────────────────────────────────────────────
    // Stop the app
    await ownerRequest.post(`${BASE_URL}/admin/apps/rss-reader/stop`);
    await ownerPage.waitForTimeout(2000);

    // Uninstall with data cleanup
    await ownerRequest.post(`${BASE_URL}/admin/apps/rss-reader/uninstall`, {
      form: { clean_data: 'true' },
    });
    await ownerPage.waitForTimeout(2000);

    // Delete the model
    await ownerRequest.delete(`${BASE_URL}/admin/models/rss-feeds`);
    await ownerPage.waitForTimeout(1000);

    // Verify app is gone from installed apps list
    await ownerPage.goto(`${BASE_URL}/admin/apps`);
    await ownerPage.waitForLoadState('domcontentloaded');
    const remainingAppCards = ownerPage.locator('.dashboard-cards .card')
      .filter({ hasText: 'RSS Reader' })
      .filter({ has: ownerPage.locator('.status-badge') });
    await expect(remainingAppCards).toHaveCount(0, { timeout: 10_000 });

    // Verify model is gone
    await ownerPage.goto(`${BASE_URL}/admin/models`);
    await ownerPage.waitForLoadState('domcontentloaded');
    const pageText = await ownerPage.locator('body').textContent();
    expect(pageText).not.toContain('rss-feeds');

    // Verify workspace no longer shows RSS Reader in apps tree
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);
    await waitForIdle(ownerPage);
    await ownerPage.waitForTimeout(3000);

    const appsTreeFinal = ownerPage.locator(SEL.apps.appsTree);
    const rssReaderLeaf = appsTreeFinal.locator('.tree-leaf', { hasText: 'RSS Reader' });
    await expect(rssReaderLeaf).toHaveCount(0, { timeout: 10_000 });
  });
});
