async (page) => {
  const D = '/Users/Ganesh.Dhumal/voice/.playwright-mcp/mobile/';
  const res = {}, errs = [];
  page.on('console', m => { if (m.type() === 'error') errs.push(m.text().slice(0, 120)); });
  const check = async (name) => {
    await page.waitForTimeout(900);
    const m = await page.evaluate(() => {
      const W = innerWidth, bad = [], tiny = [];
      for (const e of document.querySelectorAll('body *')) {
        const r = e.getBoundingClientRect(); if (!r.width || e.closest('[inert],[hidden]')) continue;
        let p = e.parentElement, clipped = false;
        while (p && p !== document.body) { const o = getComputedStyle(p).overflowX; if (o === 'auto' || o === 'scroll' || o === 'hidden') { clipped = true; break } p = p.parentElement }
        if (r.right > W + 1 && !clipped) bad.push((e.tagName + '.' + e.className).slice(0, 40) + ' →' + Math.round(r.right));
        if (e.matches('button,input:not([type=checkbox]):not([type=radio]),select,textarea') && !e.closest('[inert]') && r.height < 30) tiny.push((e.innerText || e.name || e.type || '').slice(0, 20) + ' ' + Math.round(r.height) + 'px');
      }
      const scrollers = [...document.querySelectorAll('main *')].filter(e => { const o = getComputedStyle(e).overflowX; return (o === 'auto' || o === 'scroll') && e.scrollWidth > e.clientWidth + 2 }).map(e => (e.tagName + '.' + e.className).slice(0, 30) + ' ' + e.scrollWidth + '/' + e.clientWidth);
      return { docW: document.documentElement.scrollWidth, W, overflow: bad.slice(0, 6), nOverflow: bad.length, sideScroll: scrollers.slice(0, 4), tiny: tiny.slice(0, 6), nTiny: tiny.length };
    });
    const h = await page.evaluate(() => Math.max(document.documentElement.scrollHeight, ...[...document.querySelectorAll('#shade:not([hidden]) #box *, [role=dialog] *')].map(e => e.scrollHeight)));
    await page.setViewportSize({ width: 390, height: Math.min(h + 100, 6000) }); await page.waitForTimeout(300);
    await page.screenshot({ path: D + name + '.png', fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    res[name] = m;
  };
  const menu = async (label) => { await page.locator('[data-action=more]').click(); await page.waitForTimeout(500); await page.getByRole('button', { name: label, exact: true }).last().click(); await page.waitForTimeout(900); };
  const text = async () => (await page.evaluate(() => (document.querySelector('#shade:not([hidden]) #box') || document.querySelector('main')).innerText)).replace(/\s+/g, ' ').slice(0, 260);
  const closeAll = async () => { for (let i = 0; i < 3; i++) { const open = await page.evaluate(() => !!document.querySelector('#shade:not([hidden]) #box')); if (!open) break; await page.locator('#box [data-action=close]').first().click(); await page.waitForTimeout(300); } };
  const step = async (name, fn) => { await closeAll(); try { await fn(); await check(name); res[name].text = await text(); } catch (e) { res[name] = { error: String(e).slice(0, 200) }; } };

  await page.reload(); await page.waitForTimeout(1200);
  await step('01-agents', () => menu('AI agents'));
  await step('02-profile', () => page.getByRole('button', { name: 'Live profile' }).first().click());
  res.profileButtons = await page.evaluate(() => [...document.querySelectorAll('#shade:not([hidden]) #box button')].map(b => b.innerText.trim()).filter(Boolean));
  await step('03-configure', async () => { await menu('AI agents'); await page.getByRole('button', { name: 'Configure' }).first().click(); });
  res.configureButtons = await page.evaluate(() => [...document.querySelectorAll('#shade:not([hidden]) #box button')].map(b => b.innerText.trim()).filter(Boolean));
  await step('04-documents', async () => { await menu('AI agents'); await page.getByRole('button', { name: 'Configure' }).first().click(); await page.waitForTimeout(700); await page.locator('#shade:not([hidden]) #box').getByRole('button', { name: /document/i }).first().click(); });
  await step('05-settings', () => menu('Settings'));
  await step('06-reports', () => menu('Reports'));
  await step('07-calls', () => menu('Calls'));
  await step('08-call-detail', () => page.locator('main').getByText(/ending 2345/).first().click());
  await step('09-platform-admin', () => menu('Platform admin'));
  res.consoleErrors = errs;
  return res;
}
