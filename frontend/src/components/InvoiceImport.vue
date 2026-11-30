<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Button, Dialog, LoadingIndicator, toast } from 'frappe-ui'
import { call, uploadFile } from '@/api'
import { money } from '@/format'

/** Same flow and rules as the wallet import: upload → review every row → Frappe Data Import. */
const open = defineModel<boolean>('open', { default: false })
const props = defineProps<{ mode: 'files' | 'csv' }>()
const emit = defineEmits<{ done: [] }>()

type Action = 'create' | 'update' | 'skip' | 'renumber'
interface Row {
  row: number; file?: string; invoice_number: string; original: string; action: Action; client: string
  client_label: string; new_client: boolean; wallet: string; errors: string[]; warnings: string[]; found?: string[]
  values: Record<string, string>; summary: { date: string; amount: number | null; currency: string; tax: string; total: number | null }
}
const step = ref<'upload' | 'review' | 'running' | 'done'>('upload')
const busy = ref(false)
const rows = ref<Row[]>([])
const unread = ref<{ file: string; message: string }[]>([])
const ignored = ref<string[]>([])
const withAddress = ref<Set<string>>(new Set())
const numbers = ref<Set<string>>(new Set())
const clients = ref<string[]>([])
const wallets = ref<string[]>([])
const result = ref<any>(null)
const input = ref<HTMLInputElement | null>(null)
const keptFiles = computed(() => rows.value.map((r) => r.values.source_file).filter(Boolean))

watch(open, (v, old) => {
  if (v) reset()
  else if (old && step.value === 'review' && keptFiles.value.length) discard()
})
function reset() { step.value = 'upload'; rows.value = []; unread.value = []; result.value = null; busy.value = false }
function discard() { call('supabill.api.invoice_import.discard_files', { file_urls: keptFiles.value }).catch(() => {}) }
function again() { if (keptFiles.value.length && step.value === 'review') discard(); reset() }

function load(r: any, names: Record<string, string> = {}) {
  // show the names the user chose (Frappe may rename duplicates when storing them)
  for (const x of r.rows) if (x.values?.source_file && names[x.values.source_file]) x.file = names[x.values.source_file]
  numbers.value = new Set(r.existing_numbers)
  clients.value = r.clients
  wallets.value = r.wallets
  rows.value = r.rows.map((x: any) => ({ ...x, original: x.invoice_number }))
  unread.value = r.unread || []
  ignored.value = r.ignored_columns || []
  withAddress.value = new Set(r.clients_with_address || [])
  if (!rows.value.length) { toast.error(unread.value.length ? 'None of the files could be read' : 'The file has no invoice rows'); return }
  step.value = 'review'
}
async function pick(e: Event) {
  const files = Array.from((e.target as HTMLInputElement).files ?? [])
  ;(e.target as HTMLInputElement).value = ''
  if (!files.length) return
  const ok = props.mode === 'csv' ? /\.csv$/i : /\.(pdf|docx)$/i
  const bad = files.filter((f) => !ok.test(f.name))
  if (bad.length) return toast.error(props.mode === 'csv' ? 'Choose a .csv file' : `Only PDF and Word (.docx) files: ${bad.map((f) => f.name).join(', ')}`)
  if (props.mode === 'csv' && files.length > 1) return toast.error('Choose one CSV file')
  if (files.length > 50) return toast.error('At most 50 files at a time')
  busy.value = true
  try {
    const urls: string[] = []
    const names: Record<string, string> = {}
    for (const f of files) { const u = await uploadFile(f); urls.push(u); names[u] = f.name }
    const res = props.mode === 'csv'
      ? await call('supabill.api.invoice_import.review_csv', { file_url: urls[0] })
      : await call('supabill.api.invoice_import.review_files', { file_urls: urls })
    for (const u of res.unread || []) { const hit = Object.entries(names).find(([url]) => url.endsWith('/' + u.file)); if (hit) u.file = hit[1] }
    load(res, names)
  } catch (err: any) { toast.error(err.message) } finally { busy.value = false }
}

const exists = (r: Row) => numbers.value.has(r.invoice_number.trim())
function setNumber(r: Row, v: string) {
  r.invoice_number = v
  if (!numbers.value.has(v.trim())) r.action = v.trim() === r.original ? 'create' : 'renumber'
  else if (r.action !== 'update' && r.action !== 'skip') r.action = 'skip'
}
function choices(r: Row): { value: Action; label: string }[] {
  return exists(r)
    ? [{ value: 'update', label: 'Update register fields' }, { value: 'skip', label: 'Skip' }, { value: 'renumber', label: 'Import with a new number' }]
    : [{ value: r.invoice_number.trim() === r.original ? 'create' : 'renumber', label: 'Create' }, { value: 'skip', label: 'Skip' }]
}
const NUMBER_ERR = /more than once|Invoice number/i
const WALLET_ERR = /wallet/i
const ADDRESS_ERR = /address/i
/** Mirrors the server rule: a bill-to address from the file, or from the chosen existing client. */
function addressProblem(r: Row): string {
  if ((r.values.client_address || '').trim()) return ''
  if (r.client) return withAddress.value.has(r.client) ? '' : `Client ${r.client} has no address — add it under Clients or in the Client Address column`
  return `New client ${r.client_label} needs an address — fill Client Address or pick an existing client`
}
function problem(r: Row): string {
  if (r.action === 'skip') return ''
  const n = r.invoice_number.trim()
  if (!n) return 'Type an invoice number'
  if (rows.value.some((o) => o !== r && o.action !== 'skip' && o.invoice_number.trim() === n)) return 'This number is used by another row'
  if (r.action === 'update') return exists(r) ? '' : 'No invoice with this number to update'
  if (exists(r)) return 'This number exists — choose Update, Skip or another number'
  if (!r.wallet) return 'Choose the wallet'
  if (!r.client && !r.client_label) return 'Choose a client'
  return addressProblem(r) || r.errors.filter((e) => !NUMBER_ERR.test(e) && !WALLET_ERR.test(e) && !ADDRESS_ERR.test(e))[0] || ''
}
/** All blocking problems of a row (not just the first), so each can get its own fix box. */
function problems(r: Row): string[] {
  const first = problem(r)
  if (!first) return []
  const list = [first]
  if (first !== addressProblem(r) && addressProblem(r)) list.push(addressProblem(r))
  for (const e of r.errors) if (!NUMBER_ERR.test(e) && !WALLET_ERR.test(e) && !ADDRESS_ERR.test(e) && !list.includes(e)) list.push(e)
  return list
}

// Fix boxes: which value the user can type for a given problem
interface Fix { field: string; label: string; kind: 'text' | 'area' | 'select'; options?: string[]; placeholder?: string }
const FIXES: [RegExp, Fix][] = [
  [/address/i, { field: 'client_address', label: 'Client address', kind: 'area', placeholder: 'Street, city, state, ZIP, country' }],
  [/CBIC/i, { field: 'cbic_rate', label: 'CBIC rate', kind: 'text', placeholder: 'e.g. 88.45' }],
  [/^Due date/i, { field: 'due_date', label: 'Due date', kind: 'text', placeholder: 'DD-MM-YYYY' }],
  [/Invoice date/i, { field: 'invoice_date', label: 'Invoice date', kind: 'text', placeholder: 'DD-MM-YYYY' }],
  [/Amount/i, { field: 'amount', label: 'Amount before tax', kind: 'text', placeholder: 'e.g. 1972.42' }],
  [/Currency/i, { field: 'currency', label: 'Currency', kind: 'text', placeholder: 'USD' }],
  [/Tax treatment/i, { field: 'tax_treatment', label: 'Tax treatment', kind: 'select', options: ['Export under LUT', 'IGST 18%', 'CGST + SGST 9+9'] }],
  [/Payment status/i, { field: 'payment_status', label: 'Payment status', kind: 'select', options: ['Pending', 'Partially received', 'Received'] }],
  [/Received \(INR\)/i, { field: 'received_inr', label: 'Received (INR)', kind: 'text' }],
  [/Bank Charges \(\$\)/i, { field: 'bank_charges_usd', label: 'Bank charges ($)', kind: 'text' }],
  [/Bank Charges \(Rs\)/i, { field: 'bank_charges_inr', label: 'Bank charges (Rs)', kind: 'text' }],
]
function fixes(r: Row): Fix[] {
  const out: Fix[] = []
  for (const p of problems(r)) {
    const hit = FIXES.find(([rx]) => rx.test(p))
    if (hit && !out.some((f) => f.field === hit[1].field)) out.push(hit[1])
  }
  return out
}
const checking = ref<Record<number, boolean>>({})
/** Saves a typed value into the row and re-runs the review rules for it on the server. */
async function applyFix(r: Row, field: string, value: string) {
  if ((r.values[field] || '') === value) return
  checking.value[r.row] = true
  try {
    const out = await call('supabill.api.invoice_import.recheck', {
      row: { row: r.row, file: r.file, invoice_number: r.invoice_number, values: r.values, edits: { [field]: value } },
    })
    r.values = out.values
    r.errors = out.errors
    r.warnings = out.warnings
    r.summary = out.summary
    if (!r.wallet && out.wallet) r.wallet = out.wallet
    if (field === 'client_address' && r.new_client && value.trim() && r.client_label) {
      // the same new client on other rows gets the same address
      for (const o of rows.value) if (o !== r && o.new_client && !o.client && o.client_label === r.client_label && !(o.values.client_address || '').trim()) {
        o.values = { ...o.values, client_address: value }
        o.errors = o.errors.filter((e) => !ADDRESS_ERR.test(e))
      }
    }
  } catch (e: any) { toast.error(e.message) } finally { checking.value[r.row] = false }
}
const blocking = computed(() => rows.value.filter((r) => problem(r)).length)
const summary = computed(() => {
  const c = { create: 0, update: 0, skip: 0 }
  for (const r of rows.value) c[r.action === 'renumber' ? 'create' : r.action]++
  return c
})
/** Optional notes shown under the row (never block the import). */
function messages(r: Row): string[] {
  if (r.action === 'skip') return []
  if (r.action === 'update') return ['Only register fields (wallet ref, received, bank charges, payment status) change; blank cells keep current values']
  return [...r.warnings, ...(r.found ? [`Found in the file: ${r.found.join(', ')}`] : [])]
}

async function start() {
  busy.value = true
  try {
    const out = await call('supabill.api.invoice_import.run_import', {
      rows: rows.value.map((r) => ({ row: r.row, file: r.file, action: r.action, invoice_number: r.invoice_number.trim(),
        client: r.client, wallet: r.wallet, values: r.values })),
    })
    if (!out.data_import) { result.value = { created: 0, updated: 0, skipped: out.skipped, failed: [], invoices: [] }; step.value = 'done'; return }
    step.value = 'running'
    for (let i = 0; i < 200; i++) {
      const st = await call('supabill.api.invoice_import.import_status', { data_import: out.data_import }, { get: true })
      if (st.finished) { result.value = { ...st, skipped: st.skipped + out.skipped }; break }
      await new Promise((res) => setTimeout(res, 1500))
    }
    if (!result.value) throw new Error('The import has not started after 5 minutes. The background worker may be stopped — ask your administrator to check it, then refresh the register.')
    step.value = 'done'
    emit('done')
  } catch (err: any) { toast.error(err.message); if (step.value === 'running') step.value = 'review' } finally { busy.value = false }
}
function template() { window.open('/api/method/supabill.api.invoice_import.download_template', '_blank') }
const title = computed(() => (props.mode === 'csv' ? 'Import invoices from CSV' : 'Import invoices from PDF / Word files'))
</script>

<template>
  <Dialog v-model:open="open" :title="title" size="7xl">
    <div v-if="step === 'upload'" class="grid gap-4 text-p-sm">
      <ol v-if="mode === 'csv'" class="list-decimal space-y-1 pl-5 text-ink-gray-7">
        <li>Download the template and fill one row per invoice. Keep the header row.</li>
        <li>Required: <b>Invoice Number, Invoice Date, Client, Currency, Amount Before Tax, Wallet</b> (the wallet name as in Wallets &amp; banks). Optional: invoice details, client details (used only for a new client) and payment fields. Dates are day first (15/04/2026). Amounts may include $ and commas. Tax Treatment: Export under LUT (default), IGST 18% or CGST + SGST 9+9.</li>
        <li>Upload it. You review every row and choose what happens to numbers that already exist before anything is saved.</li>
      </ol>
      <ol v-else class="list-decimal space-y-1 pl-5 text-ink-gray-7">
        <li>Choose one or more earlier invoices as <b>PDF</b> or <b>Word (.docx)</b> — one invoice per file.</li>
        <li>SupaBill finds the values by the words printed next to them (Invoice No, Invoice Date, Bill To, Total Due, Purpose Code, bank details…). No OCR or AI is used, so scanned (image) files can't be read.</li>
        <li>You review every invoice — number, client and wallet — before anything is saved. The original file is kept on the invoice.</li>
      </ol>
      <div class="flex flex-wrap gap-2">
        <Button v-if="mode === 'csv'" icon-left="lucide-download" label="Download CSV template" @click="template" />
        <Button variant="solid" icon-left="lucide-upload" :loading="busy" :label="mode === 'csv' ? 'Upload filled CSV' : 'Choose files'" @click="input?.click()" />
        <input ref="input" type="file" class="hidden" :multiple="mode === 'files'" :accept="mode === 'csv' ? '.csv,text/csv' : '.pdf,.docx,application/pdf'"
          :aria-label="mode === 'csv' ? 'CSV file' : 'Invoice files'" @change="pick" />
      </div>
      <p class="sb-note">Imported invoices keep their own numbers (your next number is unchanged), are locked like generated ones, and are added to the Excel workbook when Excel sync is on. The import runs through Frappe's Data Import.</p>
    </div>

    <div v-else-if="step === 'review'" class="grid gap-3 text-p-sm">
      <div class="flex flex-wrap items-center gap-2">
        {{ rows.length }} invoice{{ rows.length === 1 ? '' : 's' }}
        <span class="sb-pill sb-ok">{{ summary.create }} create</span>
        <span class="sb-pill sb-warn">{{ summary.update }} update</span>
        <span class="sb-pill sb-mute">{{ summary.skip }} skip</span>
        <span v-if="blocking" class="sb-pill sb-bad">{{ blocking }} to fix</span>
      </div>
      <div v-if="ignored.length" class="rounded-4 border border-outline-gray-2 bg-surface-gray-1 p-2 text-xs text-ink-gray-7">
        Columns not used and ignored: {{ ignored.join(', ') }}
      </div>
      <div v-if="unread.length" class="rounded-4 border border-outline-red-2 bg-surface-red-1 p-2 text-xs text-ink-red-6">
        Not read: <span v-for="u in unread" :key="u.file" class="mr-2"><b>{{ u.file }}</b> — {{ u.message }}</span>
      </div>
      <div class="max-h-[58vh] overflow-auto rounded-4 border border-outline-gray-2">
        <table class="sb-table min-w-[1150px]">
          <thead class="sticky top-0 z-10 bg-surface-base"><tr>
            <th class="pl-3">{{ mode === 'csv' ? 'Row' : 'File' }}</th><th>Invoice no.</th><th>In SupaBill</th><th>What to do</th>
            <th>Date</th><th>Client</th><th>Wallet</th><th class="sb-num">Amount</th><th>Tax</th></tr></thead>
          <tbody>
            <template v-for="r in rows" :key="r.row">
            <tr :class="{ 'opacity-60': r.action === 'skip' }">
              <td class="max-w-40 truncate pl-3 text-ink-gray-5" :title="r.file || ''">{{ r.file || r.row }}</td>
              <td><input class="cell w-40" :value="r.invoice_number" :aria-label="`Invoice number, ${r.file || 'row ' + r.row}`" @input="(e: any) => setNumber(r, e.target.value)" /></td>
              <td><span class="sb-pill" :class="exists(r) ? 'sb-warn' : 'sb-ok'">{{ exists(r) ? 'Exists' : 'New' }}</span></td>
              <td><select class="cell" :value="r.action" :aria-label="`Action, ${r.file || 'row ' + r.row}`" @change="(e: any) => (r.action = e.target.value)">
                <option v-for="c in choices(r)" :key="c.value" :value="c.value">{{ c.label }}</option></select></td>
              <td class="whitespace-nowrap">{{ r.summary.date }}</td>
              <td>
                <select class="cell max-w-52" :value="r.client" :disabled="r.action === 'update' || r.action === 'skip'" :aria-label="`Client, ${r.file || 'row ' + r.row}`" @change="(e: any) => (r.client = e.target.value)">
                  <option v-if="r.new_client && r.client_label" value="">Create new: {{ r.client_label }}</option>
                  <option v-else-if="!r.client" value="" disabled>Choose…</option>
                  <option v-for="c in clients" :key="c" :value="c">{{ c }}</option>
                </select>
              </td>
              <td>
                <select class="cell" :value="r.wallet" :disabled="r.action === 'update' || r.action === 'skip'" :aria-label="`Wallet, ${r.file || 'row ' + r.row}`" @change="(e: any) => (r.wallet = e.target.value)">
                  <option value="" disabled>Choose…</option>
                  <option v-for="w in wallets" :key="w" :value="w">{{ w }}</option>
                </select>
              </td>
              <td class="sb-num whitespace-nowrap">{{ r.summary.amount ? money(r.summary.amount, r.summary.currency || 'USD') : '—' }}</td>
              <td class="whitespace-nowrap text-xs">{{ r.summary.tax || '—' }}</td>
            </tr>
            <tr v-if="problems(r).length || messages(r).length" class="msg-row">
              <td></td>
              <td colspan="8" class="pb-2 pt-0 text-xs">
                <div v-for="p in problems(r)" :key="p" class="font-medium text-ink-red-6">✕ {{ p }}</div>
                <div v-if="fixes(r).length" class="mt-1.5 flex flex-wrap items-end gap-3 rounded-4 bg-surface-gray-1 p-2">
                  <label v-for="f in fixes(r)" :key="f.field" class="flex flex-col gap-1 text-ink-gray-6">
                    <span>{{ f.label }}</span>
                    <textarea v-if="f.kind === 'area'" class="cell !h-14 w-80 !leading-5" :placeholder="f.placeholder" :value="r.values[f.field] || ''"
                      :aria-label="`${f.label}, ${r.file || 'row ' + r.row}`" @change="(e: any) => applyFix(r, f.field, e.target.value)" />
                    <select v-else-if="f.kind === 'select'" class="cell" :value="r.values[f.field] || ''" :aria-label="`${f.label}, ${r.file || 'row ' + r.row}`"
                      @change="(e: any) => applyFix(r, f.field, e.target.value)">
                      <option value="" disabled>Choose…</option><option v-for="o in f.options" :key="o" :value="o">{{ o }}</option>
                    </select>
                    <input v-else class="cell w-36" :placeholder="f.placeholder" :value="r.values[f.field] || ''" :aria-label="`${f.label}, ${r.file || 'row ' + r.row}`"
                      @change="(e: any) => applyFix(r, f.field, e.target.value)" />
                  </label>
                  <span v-if="checking[r.row]" class="pb-1 text-ink-gray-5">Checking…</span>
                  <span v-else class="pb-1 text-ink-gray-5">Type the value and press Tab — the row is re-checked.</span>
                </div>
                <div v-for="m in messages(r)" :key="m" class="text-ink-amber-7">! {{ m }}</div>
              </td>
            </tr>
            </template>
          </tbody>
        </table>
      </div>
      <div class="flex justify-end gap-2">
        <Button :label="mode === 'csv' ? 'Choose another file' : 'Choose other files'" @click="again" />
        <Button variant="solid" :loading="busy" :disabled="!!blocking" :label="`Import ${summary.create + summary.update} invoice${summary.create + summary.update === 1 ? '' : 's'}`" @click="start" />
      </div>
    </div>

    <div v-else-if="step === 'running'" class="flex items-center gap-3 py-10 text-p-sm"><LoadingIndicator class="size-5" /> Importing through Data Import…</div>

    <div v-else class="grid gap-3 text-p-sm">
      <div class="flex flex-wrap gap-2">
        <span class="sb-pill sb-ok">{{ result.created }} created</span>
        <span class="sb-pill sb-warn">{{ result.updated }} updated</span>
        <span class="sb-pill sb-mute">{{ result.skipped }} skipped</span>
        <span v-if="result.failed.length" class="sb-pill sb-bad">{{ result.failed.length }} failed</span>
      </div>
      <ul v-if="result.invoices.length" class="max-h-48 list-disc overflow-auto pl-5"><li v-for="w in result.invoices" :key="w.invoice_number">{{ w.invoice_number }} — {{ w.result }}</li></ul>
      <p v-if="result.blocked" class="font-medium text-ink-red-6">Nothing was imported — Frappe's Data Import stopped the file because of these problems:</p>
      <ul v-if="result.failed.length" class="list-disc pl-5 text-ink-red-6"><li v-for="(f, i) in result.failed" :key="i"><span v-if="f.rows?.length">Row {{ f.rows.join(', ') }}: </span>{{ f.message }}</li></ul>
      <div class="flex justify-end gap-2"><Button label="Import more" @click="reset" /><Button variant="solid" label="Done" @click="open = false" /></div>
    </div>
  </Dialog>
</template>

<style scoped>
.msg-row td { border-top: 0; }
.cell { @apply h-7 py-0 leading-7 rounded-3 border border-outline-gray-2 bg-transparent px-1.5 text-p-sm text-ink-gray-8 focus:border-outline-gray-4 focus:outline-none disabled:opacity-50; }
</style>
