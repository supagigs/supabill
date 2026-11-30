// The invoice CSV that failed on staging (30 Nov): old 33-column template, "$1,972.42", day-first dates,
// new clients without an address, SAC typos. Checks the review explains every problem and the import then lands.
const { chromium } = require('playwright');
const fs = require('fs'), os = require('os'), path = require('path');
const BASE = process.env.SB_BASE || 'http://supabill.local:8001', OUT = process.argv[2] || '.';
const results = [];
const check = (name, ok, extra = '') => results.push(`${ok ? 'PASS' : 'FAIL'}  ${name}${extra ? '  — ' + extra : ''}`);
const T = 'UF' + Date.now().toString(36).toUpperCase();
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'sbuf-'));
const HEAD = 'Invoice Number,If Invoice Exists,Invoice Date,Due Date,Client,Create Client If Missing,Client Address,Client Country,Client Email,Attention,Currency,Amount Before Tax,Tax Treatment,Total As Printed,Description,SAC Code,HSN Code,Purpose Code,Wallet,Project,Milestone,Billing Period,CBIC Rate,Wallet Reference,Upwork Invoice,Upwork Account Holder,Received (INR),Bank Charges ($),Bank Charges (Rs),Payment Status,Invoice Status,IRM Number,EDPMS Status';
const FILE = '﻿' + [HEAD,
  `${T}/023,,09-10-2026,09-10-2026,Matrix ${T},,,,,,USD," $1,972.42 ",," $1,972.42 ",Technical Services,988313,,P0802,Briskpe,,,Oct-26,96.2,,,,,,,,,,`,
  `${T}/024,,15-10-2026,15-10-2026,Madli ${T},,,,,,USD," $1,118.00 ",," $1,118.00 ",Technical Services,988313,,P0802,Briskpe,,,Oct-26,94.6,,,,,,,,,,`,
  `${T}/025,,25-10-2026,25-10-2026,Madli ${T},,,,,,USD, $867.00 ,, $867.00 ,Technical Services,988313,,P0802,briskpe,,,Oct-26,94.45,,,,,,,,,,`,
].join('\r\n') + '\r\n';

(async () => {
  fs.writeFileSync(path.join(TMP, 'user.csv'), FILE);
  const b = await chromium.launch({ args: ['--host-resolver-rules=MAP *.local 127.0.0.1', '--no-proxy-server'] });
  const c = await b.newContext({ viewport: { width: 1280, height: 860 }, deviceScaleFactor: 2 });
  await c.request.post(BASE + '/api/method/login', { form: { usr: 'ui.manager@example.com', pwd: 'Test@12345!' } });
  const p = await c.newPage();
  const errors = [];
  p.on('pageerror', (e) => errors.push(e.message));
  await p.goto(BASE + '/supabill/register');
  // a dedicated existing client with an address (so other tests' demo clients stay untouched)
  const H = { 'X-Frappe-CSRF-Token': await p.evaluate(() => window.csrf_token) };
  const mk = await c.request.post(BASE + '/api/method/supabill.api.setup.save_client', { headers: H, data: { values: {
    client_name: 'UF Client ' + T, address: '1 Test Road, Austin, TX', country: 'United States', currency: 'USD', wallet: 'Briskpe',
    tax_treatment: 'Export under LUT', payment_terms_days: 0 } } });
  if (!mk.ok()) throw new Error('client: ' + (await mk.text()).slice(0, 200));
  await p.reload(); await p.getByRole('button', { name: 'Import invoices' }).waitFor();
  await p.getByRole('button', { name: 'Import invoices' }).click();
  await p.getByText('From CSV').click();
  await p.getByLabel('CSV file').setInputFiles(path.join(TMP, 'user.csv'));
  const dlg = p.getByRole('dialog');
  await dlg.getByText(/3 invoices/).first().waitFor({ timeout: 30000 });
  const txt = await dlg.innerText();
  check('Old template columns are listed as ignored', /Columns not used and ignored: .*Upwork Invoice/.test(txt));
  check('Reason is shown in full under each row (not cut off)', (await dlg.getByText(/needs an address/).count()) === 3);
  check('SAC typo is flagged as a warning', (await dlg.getByText(/SAC code 988313 is not in your SAC\/HSN list/).count()) === 3);
  check('Dates and $ amounts read correctly', /2026-10-09/.test(txt) && /\$1,972\.42/.test(txt) && /\$867\.00/.test(txt));
  check('Lower-case wallet name matched', (await p.getByLabel('Wallet, row 4').inputValue()) === 'Briskpe');
  const btn = dlg.getByRole('button', { name: /^Import \d+ invoice/ });
  check('Import is blocked until addresses are fixed', await btn.isDisabled());
  await p.screenshot({ path: OUT + '/70-user-file-review.png' });
  check('Fix boxes appear under blocked rows', (await p.getByLabel(/^Client address, row /).count()) === 3);
  // fix in the review: type the address for Matrix, and once for Madli (its second row gets it too)
  await p.getByLabel('Client address, row 2').fill('700 Canal Street, Stamford, CT 06902, United States');
  await Promise.all([p.waitForResponse((r) => r.url().includes('invoice_import.recheck')), p.getByLabel('Client address, row 2').press('Tab')]);
  await p.getByLabel('Client address, row 3').fill('12 Test Lane, Toronto, Canada');
  await Promise.all([p.waitForResponse((r) => r.url().includes('invoice_import.recheck')), p.getByLabel('Client address, row 3').press('Tab')]);
  await p.waitForTimeout(400);
  check('Same new client on another row gets the typed address', (await p.getByLabel('Client address, row 4').count()) === 0);
  await p.screenshot({ path: OUT + '/73-review-fixed-inline.png' });
  check('Typing the addresses in the review clears every problem', await btn.isEnabled());
  // a different fix: an existing client can still be picked instead
  await p.getByLabel('Client, row 4').selectOption('UF Client ' + T);
  check('Picking an existing client also works', await btn.isEnabled());
  await btn.click();
  await dlg.getByText(/created/).first().waitFor({ timeout: 120000 });
  const res = (await dlg.innerText()).replace(/\s+/g, ' ');
  check('Import finishes: 3 created, nothing failed', /3 created/.test(res) && !/failed/.test(res), res.slice(0, 160));
  await dlg.getByRole('button', { name: 'Done' }).click();
  await p.getByLabel('Search register').fill(T);
  await p.waitForTimeout(900);
  check('The 3 invoices are listed in the Sales register', (await p.getByText(new RegExp(`^${T}/02[345]$`)).count()) === 3);
  const inv = (await (await c.request.get(BASE + '/api/resource/SB Invoice/' + encodeURIComponent(T + '/023'))).json()).data;
  check('Typed address is on the invoice and the new client', inv && inv.billing_address.startsWith('700 Canal Street') &&
    (await (await c.request.get(BASE + '/api/resource/SB Client/' + encodeURIComponent('Matrix ' + T))).json()).data.address.startsWith('700 Canal Street'));
  await p.screenshot({ path: OUT + '/71-user-file-in-register.png' });
  check('No page errors', errors.length === 0, errors.join(' | '));
  await b.close();
  console.log(results.join('\n'));
  process.exit(results.some((x) => x.startsWith('FAIL')) ? 1 : 0);
})().catch((e) => { console.log(results.join('\n')); console.error(e); process.exit(1); });
