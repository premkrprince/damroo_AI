const byId = (id) => document.getElementById(id);
const format = new Intl.NumberFormat('en-US');
const textFilters = ['diagnosis', 'drug', 'lab'];
const numberFilters = ['threshold', 'age', 'days'];

async function getJson(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.message);
  return data;
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

function currentFilters() {
  const filters = { mode: byId('mode').value };
  for (const key of textFilters) {
    const value = byId(key).value.trim();
    if (value) filters[key] = value;
  }
  for (const key of numberFilters) {
    const field = byId(key);
    if (field.value !== '' && !field.disabled) filters[key] = field.valueAsNumber;
  }
  return filters;
}

function describe(filters) {
  if (filters.mode === 'general') return 'Unique patients matching the selected criteria.';
  const lab = (filters.lab ?? '4548-4') === '4548-4' ? 'HbA1c' : `Lab ${filters.lab}`;
  const days = filters.days ? ` within ${filters.days} days` : ' on a later calendar day';
  const unit = lab === 'HbA1c' ? '%' : '';
  return `${lab} above ${filters.threshold ?? 5.7}${unit}${days} after first treatment, aged ${filters.age ?? 18} or over at treatment.`;
}

async function runQuery() {
  const button = byId('run');
  const filters = currentFilters();
  button.disabled = true;
  byId('count').textContent = '…';
  byId('result-note').textContent = 'Running the research query…';
  try {
    const result = await getJson('/api/count', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(filters),
    });
    byId('count').textContent = result.status === 'ok' ? format.format(result.count) : '—';
    byId('result-note').textContent = result.status === 'ok' ? describe(filters) : result.message;
  } catch (error) {
    byId('count').textContent = '—';
    byId('result-note').textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

async function loadQuality() {
  try {
    const records = Object.entries(await getJson('/api/quality'));
    for (const [key, label] of [['input', 'Source rows'], ['accepted', 'Kept rows'], ['rejected', 'Rejected rows']]) {
      const total = records.reduce((sum, [, row]) => sum + row[key], 0);
      const metric = element('div', '', 'metric');
      metric.append(element('strong', format.format(total)), element('p', label));
      byId('metrics').append(metric);
    }
    const table = document.createElement('table');
    const header = table.createTHead().insertRow();
    for (const label of ['Source', 'Read', 'Kept', 'Rejected', 'Reasons']) {
      const cell = element('th', label);
      cell.scope = 'col';
      header.append(cell);
    }
    const body = table.createTBody();
    for (const [source, row] of records) {
      const entry = body.insertRow();
      entry.append(element('td', `${source}.csv`));
      for (const key of ['input', 'accepted', 'rejected']) {
        entry.append(element('td', format.format(row[key]), 'number'));
      }
      const reasons = Object.entries(row.reasons).sort((a, b) => b[1] - a[1]);
      const text = reasons.map(([reason, count]) => `${reason.replaceAll('_', ' ')} (${format.format(count)})`);
      entry.append(element('td', text.join(', ') || '—', 'reason'));
    }
    byId('quality-table').replaceChildren(table);
    const normalizations = [
      ['timestamps_to_dates', 'Accepted primary timestamps converted to calendar dates'],
      ['optional_dates_blank', 'Blank optional dates kept as null'],
      ['drug_names_standardized', 'Medication names standardized'],
      ['numeric_values_parsed', 'Numeric lab values parsed'],
      ['text_values_omitted', 'Free-text observation values withheld'],
    ];
    for (const [key, label] of normalizations) {
      const total = records.reduce((sum, [, row]) => sum + (row[key] ?? 0), 0);
      byId('normalization-details').append(element('dt', label), element('dd', format.format(total)));
    }
  } catch (error) {
    byId('quality-table').textContent = error.message;
  }
}

async function runDemo() {
  const output = byId('demo-output');
  byId('run-demo').disabled = true;
  output.textContent = 'Running fixture checks…';
  try {
    const results = await getJson('/api/demo');
    output.replaceChildren(...results.map((result) => {
      const card = element('article', '', 'demo-card');
      card.append(element('h3', result.label), element('p', result.input));
      const status = `${result.passed ? 'Pass' : 'Fail'} · ${result.result.replaceAll('_', ' ')}`;
      card.append(element('p', status, result.passed ? 'status' : 'status failure'));
      return card;
    }));
  } catch (error) {
    output.textContent = error.message;
  } finally {
    byId('run-demo').disabled = false;
  }
}

byId('filters').addEventListener('submit', (event) => {
  event.preventDefault();
  runQuery();
});
byId('mode').addEventListener('change', () => {
  const isCohort = byId('mode').value === 'cohort';
  byId('cohort-fields').hidden = !isCohort;
  byId('age').disabled = !isCohort;
  byId('days').disabled = !isCohort;
  const defaults = { diagnosis: '44054006', drug: 'metformin', lab: '4548-4', threshold: '5.7', age: '18' };
  for (const [field, value] of Object.entries(defaults)) byId(field).value = isCohort ? value : '';
  byId('days').value = '';
});
byId('run-demo').addEventListener('click', runDemo);
loadQuality();
runQuery();
