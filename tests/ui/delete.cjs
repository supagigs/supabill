// Delete a cancelled invoice (number reuse) and delete a draft EDF. Needs demo data.
const { chromium } = require('playwright');
const BASE = process.env.SB_BASE || 'http://supabill.local:8001', OUT = process.argv[2] || '.';
const results = [];
const check = (name, ok, extra = '') => results.push(`${ok ? 'PASS' : 'FAIL'}  ${name}${extra ? '  — ' + extra : ''}`);
(async () => {
  const b = await chromium.launch({ args: ['--host-resolver-rules=MAP *.local 127.0.0.1', '--no-proxy-server'] });
  const c = await b.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
  await c.request.post(BASE + '/api/method/login', { form: { usr: 'ui.manager@example.com', pwd: 'Test@12345!' } });
  const p = await c.newPage();
  const errors = [];
  p.on('pageerror', (e) => errors.push(e.message));
  await p.goto(BASE + '/supabill/register');
  await p.getByRole('button', { name: 'Import invoices' }).waitFor();
  const H = { 'X-Frappe-CSRF-Token': await p.evaluate(() => window.csrf_token) };
  const api = async (m, data) => (await (await c.request.post(BASE + '/api/method/' + m, { headers: H, data })).json()).message;
  const settings = async () => (await (await c.request.get(BASE + '/api/method/supabill.api.setup.get_settings')).json()).message;

  // a fresh invoice = the latest number
  const boot = (await (await c.request.get(BASE + '/api/method/supabill.api.invoice.bootstrap')).json()).message;
  // own client, so demo clients' "last invoice" (used by other tests) stays untouched
  const cname = 'Delete Test Client';
  if (!boot.clients.find((x) => x.name === cname)) {
    const mk = await c.request.post(BASE + '/api/method/supabill.api.setup.save_client', { headers: H, data: { values: {
      client_name: cname, address: '1 Test Road, Austin, TX', country: 'United States', currency: 'USD', wallet: 'Briskpe',
      tax_treatment: 'Export under LUT', payment_terms_days: 0 } } });
    if (!mk.ok()) throw new Error('client: ' + (await mk.text()).slice(0, 200));
  }
  const client = { name: cname };
  const made = await api('supabill.api.invoice.create_invoice', { payload: { client: client.name, invoice_date: new Date().toISOString().slice(0, 10),
    items: [{ description: 'Delete test', qty: 1, rate: 10 }], client_request_id: 'del-' + Date.now() } });
  const name = made.name;
  const nextBefore = (await settings()).next_invoice_number;
  await p.reload();
  await p.getByLabel('Search register').fill(name); await p.waitForTimeout(800);
  check('Running invoice has no Delete (cancel first)', (await p.getByRole('button', { name: `Delete ${name}` }).count()) === 0);
  await p.getByRole('button', { name: 'Cancel', exact: true }).first().click();
  await p.getByRole('dialog').getByRole('button', { name: 'Cancel invoice' }).click();
  await p.getByRole('button', { name: `Delete ${name}` }).waitFor({ timeout: 15000 });
  check('Cancelled invoice offers Delete', true);
  await p.getByRole('button', { name: `Delete ${name}` }).click();
  await p.screenshot({ path: OUT + '/72-delete-invoice-confirm.png' });
  await p.getByRole('dialog').getByRole('button', { name: 'Delete invoice' }).click();
  await p.getByText(new RegExp(`${name.replace(/[/]/g, '\\/')} deleted — the next invoice will be ${name.replace(/[/]/g, '\\/')}`)).waitFor({ timeout: 15000 });
  check('Toast says the number will be reused', true);
  check('Counter rolled back by one', (await settings()).next_invoice_number === nextBefore - 1);
  await p.waitForTimeout(800);
  check('Deleted invoice is gone from the register', (await p.getByText(name, { exact: true }).count()) === 0);
  const again = await api('supabill.api.invoice.create_invoice', { payload: { client: client.name, invoice_date: new Date().toISOString().slice(0, 10),
    items: [{ description: 'Delete test 2', qty: 1, rate: 10 }], client_request_id: 'del2-' + Date.now() } });
  check('Next invoice reuses the freed number', again.name === name, again.name);

  // draft EDF delete
  const month = new Date().toISOString().slice(0, 7);
  await p.goto(BASE + '/supabill/edf');
  await p.getByRole('tab', { name: new RegExp(new Date().toLocaleDateString('en-GB', { month: 'long', year: 'numeric' })) }).click();
  await p.getByText('2B. Services provided').waitFor();
  await p.getByLabel('Form No. (from bank)').fill('DEL-1'); await p.getByLabel('Form No. (from bank)').press('Tab'); await p.waitForTimeout(800);
  await p.getByRole('button', { name: 'Delete draft' }).click();
  await p.getByRole('dialog').getByRole('button', { name: 'Delete draft' }).click();
  await p.getByText('Draft deleted').waitFor();
  await p.waitForTimeout(800);
  check('After delete, a fresh draft shows (saved edits gone)', (await p.getByLabel('Form No. (from bank)').inputValue()) === '');
  await api('supabill.api.edf.mark_filed', { month, bank_reference: 'R' });
  await p.reload(); await p.getByRole('tab').first().waitFor();
  await p.getByRole('tab', { name: new RegExp(new Date().toLocaleDateString('en-GB', { month: 'long', year: 'numeric' })) }).click();
  await p.getByText(/EDF filed with/).waitFor();
  check('Filed EDF has no Delete draft button', (await p.getByRole('button', { name: 'Delete draft' }).count()) === 0);
  await api('supabill.api.edf.reopen', { month });
  await c.close();

  const u = await b.newContext();
  await u.request.post(BASE + '/api/method/login', { form: { usr: 'ui.user@example.com', pwd: 'Test@12345!' } });
  const up = await u.newPage(); await up.goto(BASE + '/supabill/edf'); await up.getByRole('tab').first().waitFor();
  check('SupaBill User sees no Delete draft', (await up.getByRole('button', { name: 'Delete draft' }).count()) === 0);
  const t = await up.evaluate(() => window.csrf_token);
  const r = await u.request.post(BASE + '/api/method/supabill.api.edf.delete_draft', { headers: { 'X-Frappe-CSRF-Token': t }, data: { month } });
  check('SupaBill User cannot delete a draft through the API', r.status() === 403, String(r.status()));
  await u.close();
  check('No page errors', errors.length === 0, errors.join(' | '));
  await b.close();
  console.log(results.join('\n'));
  process.exit(results.some((x) => x.startsWith('FAIL')) ? 1 : 0);
})().catch((e) => { console.log(results.join('\n')); console.error(e); process.exit(1); });
