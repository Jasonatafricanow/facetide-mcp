const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(require('node:path').join(__dirname, '../src/facetide/static/app.js'), 'utf8');

function makeStorage(seed = {}) {
  const map = new Map(Object.entries(seed));
  return {
    getItem: k => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => map.set(k, String(v)),
    removeItem: k => map.delete(k),
  };
}

function harness(opts = {}) {
  const fields = Object.fromEntries(['startDate', 'endDate', 'reviewConfirm', 'saveReview',
    'revisionNotice', 'stateReport', 'toast', 'goalCount', 'goalList'].map(id => [id, {
      value: '', checked: true, disabled: false, style: {},
      classList: {add() {}, remove() {}},
    }]));
  fields.startDate.value = '2026-12-01'; fields.endDate.value = '2026-12-31';
  const requests = [];
  const replaced = [];
  const sessionStorage = opts.sessionStorage || makeStorage();
  const localStorage = opts.localStorage || makeStorage();
  const win = {
    addEventListener() {},
    sessionStorage,
    localStorage,
    location: opts.location || {pathname: '/', search: '', hash: ''},
    history: {replaceState: (...args) => replaced.push(args)},
  };
  if (opts.prompt) win.prompt = opts.prompt;
  const context = vm.createContext({
    document: {getElementById: id => fields[id], querySelectorAll: () => []},
    window: win, setTimeout() {}, clearTimeout() {}, URLSearchParams,
    fetch: async (...args) => {
      requests.push(args);
      if (opts.fetch) return opts.fetch(...args);
      throw Error('unexpected request');
    },
  });
  vm.runInContext(source, context);
  return {fields, requests, replaced, sessionStorage, localStorage, context};
}

test('saving a changed period cannot confirm the cached draft', async () => {
  const {context, fields, requests} = harness();
  vm.runInContext(`state.context={period_start:'2026-11-01',period_end:'2026-11-05',
    agent_handoff:{draft:{draft_id:'old'}}};`, context);
  await vm.runInContext('saveReview()', context);
  assert.equal(requests.length, 0);
  assert.equal(fields.reviewConfirm.checked, false);
  assert.equal(fields.saveReview.disabled, true);
});

test('date edits invalidate confirmation and revision', () => {
  const {context, fields} = harness();
  vm.runInContext(`state.context={};state.revisionOf='old';invalidateReviewPeriod()`, context);
  assert.equal(vm.runInContext('state.context', context), null);
  assert.equal(vm.runInContext('state.revisionOf', context), null);
  assert.equal(fields.reviewConfirm.checked, false);
});

test('late context responses cannot restore a changed period', async () => {
  const {context} = harness();
  vm.runInContext(`api=async()=>{
    $('endDate').value='2027-01-01';return {};
  }`, context);
  assert.equal(await vm.runInContext('loadContext()', context), null);
  assert.equal(vm.runInContext('state.context', context), null);
});


test('persisted goal values are text, including unknown domain and status', () => {
  const {context, fields} = harness();
  const attack = '<img src=x onerror=alert(1)>';
  context.attack = attack;
  vm.runInContext(`state.snapshot={goals:[{status:attack,version:attack,
    title:attack,enough_condition:attack,domain_ids:[attack],indicators:{},
    updated_at:'2026-11-12',goal_id:attack}]};renderGoals()`, context);
  assert.ok(!fields.goalList.innerHTML.includes(attack));
  assert.equal((fields.goalList.innerHTML.match(/&lt;img/g)||[]).length, 6);
});

test('URL hash #token persists to sessionStorage, strips hash, and sends Bearer header', async () => {
  const {context, requests, replaced, sessionStorage} = harness({
    location: {pathname: '/', search: '?view=1', hash: '#token=op-secret-123'},
    fetch: async () => ({ok: true, status: 200, json: async () => ({token: 'csrf-1'})}),
  });
  assert.equal(sessionStorage.getItem('facetide_web_token'), 'op-secret-123');
  assert.deepEqual(replaced, [[null, '', '/?view=1']]);
  const res = await vm.runInContext(`api('/api/bootstrap')`, context);
  assert.equal(res.token, 'csrf-1');
  assert.equal(requests.length, 1);
  assert.equal(requests[0][1].headers.Authorization, 'Bearer op-secret-123');
});

test('401 response prompts for FACETIDE_WEB_TOKEN and retries with Bearer header', async () => {
  let calls = 0;
  const {context, requests, sessionStorage} = harness({
    prompt: () => '  prompted-secret  ',
    fetch: async () => {
      calls += 1;
      if (calls === 1) return {ok: false, status: 401, json: async () => ({error: 'Unauthorized'})};
      return {ok: true, status: 200, json: async () => ({token: 'csrf-2'})};
    },
  });
  const res = await vm.runInContext(`api('/api/bootstrap')`, context);
  assert.equal(res.token, 'csrf-2');
  assert.equal(requests.length, 2);
  assert.equal(requests[0][1].headers.Authorization, undefined);
  assert.equal(requests[1][1].headers.Authorization, 'Bearer prompted-secret');
  assert.equal(sessionStorage.getItem('facetide_web_token'), 'prompted-secret');
});

test('saveReview with active agent draft forwards change_band and checked evidence_refs to /api/agent-confirm', async () => {
  const extraIds = ['changeNew', 'changeStable', 'changeReceding', 'growthInput', 'realizationInput', 'reviewNote'];
  const {context, fields, requests} = harness({
    fetch: async (url) => {
      if (url === '/api/agent-confirm') {
        return {ok: true, status: 201, json: async () => ({approved_draft_id: 'dr_1'})};
      }
      return {ok: true, status: 200, json: async () => ({goals: [], history: []})};
    },
  });
  for (const id of extraIds) {
    fields[id] = {value: '', checked: false, disabled: false, style: {}, classList: {add() {}, remove() {}}};
  }
  fields.changeNew.value = '晨间散步\n';
  fields.changeStable.value = '规律作息';
  fields.changeReceding.value = '深夜咖啡';
  fields.growthInput.value = '更有边界感';
  vm.runInContext(`
    state.token = 'csrf-tok';
    state.ratings = {health: 8};
    state.context = {
      period_start: '2026-12-01',
      period_end: '2026-12-31',
      evidence: [
        {source_type: 'mrmem', source_ref: 'N1'},
        {source_type: 'journal', source_ref: 'J2'}
      ],
      agent_handoff: {draft: {draft_id: 'dr_1', draft_hash: 'h'.repeat(64)}}
    };
    document.querySelectorAll = (sel) => sel === '#evidenceList input:checked'
      ? [{dataset: {evidence: '1'}}]
      : [];
    reload = async () => {};
    nav = () => {};
  `, context);
  await vm.runInContext('saveReview()', context);
  assert.equal(requests.length, 1);
  assert.equal(requests[0][0], '/api/agent-confirm');
  const sent = JSON.parse(requests[0][1].body);
  assert.deepEqual(sent.change_band, {
    new: ['晨间散步'],
    stable: ['规律作息'],
    receding: ['深夜咖啡'],
  });
  assert.deepEqual(sent.evidence_refs, [{source_type: 'journal', source_ref: 'J2'}]);
  assert.equal(sent.personal_growth, '更有边界感');
  assert.equal(sent.user_confirmed, true);
});
