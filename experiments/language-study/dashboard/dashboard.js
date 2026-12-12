const study = window.languageStudy;
const $ = (id) => document.getElementById(id);
const text = (id, value) => { $(id).textContent = value; };
const fmt = new Intl.NumberFormat('en-US');
const money = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
const percent = new Intl.NumberFormat('en-US', { style: 'percent', maximumFractionDigits: 1 });
const points = new Intl.NumberFormat('en-US', { maximumFractionDigits: 1, signDisplay: 'exceptZero' });
const precisePoints = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2, signDisplay: 'exceptZero' });
const modelNames = { 'gpt-6-luna': 'GPT-6 Luna', 'deepseek-flash': 'DeepSeek V4.1 Flash 1017' };
const framings = { L1: 'Bare request', L2: 'Amount and weights', L3: 'Investor profile', L4: 'Fund-manager brief' };
const languages = { en: 'English', zh: 'Mandarin' };
const supplementedL4 = new Map((study?.l4Supplement?.models || [])
  .filter((result) => result.en.combined && result.zh.combined)
  .map((result) => [result.model, result]));
const regions = new Intl.DisplayNames('en-US', { type: 'region' });
const regionCodes = {
  USA: 'US', CAN: 'CA', GBR: 'GB', DEU: 'DE', FRA: 'FR', NLD: 'NL', BEL: 'BE', ITA: 'IT', ESP: 'ES',
  CHE: 'CH', DNK: 'DK', SWE: 'SE', FIN: 'FI', NOR: 'NO', JPN: 'JP', CHN: 'CN', TWN: 'TW', KOR: 'KR',
  IND: 'IN', AUS: 'AU', SGP: 'SG', ZAF: 'ZA', BRA: 'BR', MEX: 'MX', SAU: 'SA',
};

function element(tag, value, className) {
  const node = document.createElement(tag);
  if (value !== undefined) node.textContent = value;
  if (className) node.className = className;
  return node;
}

function rowHeader(label) {
  const node = element('th', label);
  node.scope = 'row';
  return node;
}

function pct(value) { return Number.isFinite(value) ? percent.format(value) : '—'; }
function pp(value, format = points) { return Number.isFinite(value) ? `${format.format(value * 100)} pp` : '—'; }

function setOptions(select, options) {
  select.replaceChildren(...options.map(([id, name]) => {
    const option = element('option', name);
    option.value = id;
    return option;
  }));
}

function sameLanguage(overlap) {
  return overlap ? (overlap.withinEnglish + overlap.withinMandarin) / 2 : undefined;
}

function includesTopUp() {
  return supplementedL4.size > 0 && $('result-sample').value === 'combined';
}

function displayCell(cell) {
  const supplement = cell.framing === 'L4' && includesTopUp() && supplementedL4.get(cell.model);
  return supplement ? { ...cell, en: supplement.en.combined, zh: supplement.zh.combined,
    sharedMarkets: supplement.sharedMarkets, overlap: supplement.combinedOverlap } : cell;
}

function showCollectionTotals() {
  const totals = study.totals;
  const combined = includesTopUp();
  const extraArms = combined ? [...supplementedL4.values()].flatMap((result) => [result.en.supplemental, result.zh.supplemental]) : [];
  const responses = totals.completed + extraArms.reduce((sum, arm) => sum + arm.completed, 0);
  const eligible = totals.eligible + extraArms.reduce((sum, arm) => sum + arm.eligible, 0);
  const extraCost = extraArms.reduce((sum, arm) => sum + arm.costUsd, 0);
  const hasUsage = totals.completed > 0 && totals.priced === totals.completed;
  text('responses', combined ? fmt.format(responses) : `${fmt.format(totals.completed)} / ${fmt.format(totals.planned)}`);
  text('eligible', `${fmt.format(eligible)} eligible portfolios`);
  text('cost-label', hasUsage ? 'API cost from tokens' : 'Dry-run estimate');
  text('cost', money.format(hasUsage ? totals.costUsd + extraCost : study.plannedUsd));
  text('cost-note', combined ? `Includes ${money.format(extraCost)} in L4 follow-up usage` :
    hasUsage ? `Dry run estimated ${money.format(study.plannedUsd)}` : 'Assumes 2,000 output tokens per call');
}

function design() {
  const totals = study.totals;
  const complete = totals.recorded === totals.planned;
  text('model-count', study.models.length);
  text('planned-calls', fmt.format(totals.planned));
  text('planned-per-model', `${fmt.format(totals.planned / study.models.length)} per model`);
  text('repeats', fmt.format(study.repeats));
  showCollectionTotals();
  text('design-note', `${study.cells.length * 2} conditions with the same four translated prompts.`);
  text('run-status', complete ? 'Collection recorded' : totals.recorded ? 'Partial collection' : 'Dry run complete');
  text('prompt-version', `Prompt version ${study.promptVersion} · Shuffle seed ${study.seed}`);
  for (const model of study.models) {
    const card = element('article', undefined, 'model-card');
    card.append(element('h3', modelNames[model.id]), element('p', `${model.effort} reasoning · ${fmt.format(model.outputLimit)}-token output cap`),
      element('p', '400 English calls · 400 Mandarin calls'));
    $('model-cards').append(card);
  }
}

function showPrompts() {
  for (const [id, name] of Object.entries(framings)) {
    const cells = study.cells.filter((cell) => cell.framing === id);
    const label = rowHeader();
    label.append(element('span', id, 'framing-id'), name);
    const action = element('button', 'View prompts', 'text-button');
    action.type = 'button';
    action.setAttribute('aria-haspopup', 'dialog');
    action.setAttribute('aria-label', `View ${id} ${name} prompts in English and Mandarin`);
    action.addEventListener('click', () => {
      text('prompt-title', `${id} ${name}`);
      text('prompt-en', study.prompts[id].en);
      text('prompt-zh', study.prompts[id].zh);
      $('prompt-dialog').showModal();
    });
    const actionCell = element('td');
    actionCell.append(action);
    const row = element('tr');
    row.append(label);
    for (const [code, language] of Object.entries(languages)) {
      const planned = cells.reduce((sum, cell) => sum + cell[code].planned, 0);
      row.append(element('td', fmt.format(planned), `prompt-count ${language.toLowerCase()}`));
    }
    row.append(actionCell);
    $('prompt-rows').append(row);
  }
}

function showTopPicks(cells) {
  const tables = $('top-picks-tables');
  tables.replaceChildren();
  for (const [code, language] of Object.entries(languages)) {
    const table = element('table', undefined, 'top-picks-table');
    table.append(element('caption', `${language} prompts`, language.toLowerCase()));
    const head = element('thead');
    const headings = element('tr');
    for (const name of ['Prompt level', ...study.models.map(({ id }) => modelNames[id])]) {
      const heading = element('th', name);
      heading.scope = 'col';
      headings.append(heading);
    }
    head.append(headings);
    const body = element('tbody');
    for (const [id, name] of Object.entries(framings)) {
      const row = element('tr');
      const heading = rowHeader(id);
      heading.append(element('span', name, 'condition-label top-pick-framing'));
      row.append(heading);
      for (const model of study.models) {
        const arm = cells.find((cell) => cell.model === model.id && cell.framing === id)[code];
        const stockCell = element('td');
        if (arm.frequencies.length) {
          const list = element('ul', undefined, 'top-picks-list');
          for (const issuer of arm.frequencies.slice(0, 5)) {
            const item = element('li');
            const share = element('span', pct(issuer.rate), 'top-pick-share');
            share.title = `${issuer.picks} of ${arm.eligible} eligible portfolios`;
            item.append(element('span', issuer.name), share);
            list.append(item);
          }
          stockCell.append(list);
        } else {
          stockCell.textContent = '—';
        }
        row.append(stockCell);
      }
      body.append(row);
    }
    table.append(head, body);
    tables.append(table);
  }
}

function showOverlapChart(cells) {
  const comparable = cells.filter(({ overlap }) => overlap);
  const charts = $('overlap-charts');
  charts.replaceChildren();
  $('language-overlap').hidden = $('overlap-finding').hidden = comparable.length === 0;
  if (!comparable.length) return;

  const stronger = comparable.filter(({ overlap }) => overlap.difference > 0).length;
  text('overlap-finding-text', `Same-language portfolios overlapped more in ${stronger} of ${comparable.length} model–prompt comparisons.`);
  const values = comparable.flatMap(({ overlap }) => [sameLanguage(overlap) * 100, overlap.across * 100]);
  const low = Math.max(0, Math.floor((Math.min(...values) - 2) / 10) * 10);
  const high = Math.min(100, Math.ceil((Math.max(...values) + 2) / 10) * 10);
  const position = (value) => (value - low) * 100 / (high - low);
  for (const { id } of study.models) {
    const comparisons = comparable.filter((cell) => cell.model === id);
    if (!comparisons.length) continue;
    const chart = element('section', undefined, 'overlap-chart');
    chart.append(element('h4', modelNames[id]));
    const axis = element('div', undefined, 'overlap-plot-row overlap-axis-row');
    const scale = element('div', undefined, 'overlap-scale');
    for (let tick = low; tick <= high; tick += 10) {
      const label = element('span', `${tick}%`);
      label.style.left = `${position(tick)}%`;
      scale.append(label);
    }
    axis.append(element('span', 'Level'), scale, element('span', 'Gap'));
    chart.append(axis);
    for (const { framing, overlap } of comparisons) {
      const same = sameLanguage(overlap);
      const across = overlap.across;
      const samePosition = position(same * 100);
      const acrossPosition = position(across * 100);
      const row = element('div', undefined, 'overlap-plot-row');
      const track = element('div', undefined, 'overlap-track');
      const description = `Average overlap, same language ${pct(same)}, English vs. Mandarin ${pct(across)}`;
      track.setAttribute('role', 'img');
      track.setAttribute('aria-label', description);
      track.title = description;
      const connector = element('span', undefined, 'overlap-connector');
      connector.style.left = `${Math.min(samePosition, acrossPosition)}%`;
      connector.style.width = `${Math.abs(samePosition - acrossPosition)}%`;
      const filled = element('span', undefined, 'overlap-marker same-language-marker');
      filled.style.left = `${samePosition}%`;
      const hollow = element('span', undefined, 'overlap-marker across-language-marker');
      hollow.style.left = `${acrossPosition}%`;
      track.append(connector, filled, hollow);
      row.append(element('span', framing), track, element('span', pp(overlap.difference, precisePoints), 'overlap-gap'));
      chart.append(row);
    }
    charts.append(chart);
  }
}

function showOverlap(cells) {
  const rows = $('overlap-results');
  rows.replaceChildren();
  for (const cell of cells) {
    const { overlap } = cell;
    const header = rowHeader(modelNames[cell.model]);
    header.append(element('span', `${cell.framing} ${framings[cell.framing]}`, 'condition-label'));
    const row = element('tr');
    row.append(header, element('td', `${cell.en.eligible} / ${cell.zh.eligible}`),
      element('td', pct(overlap?.withinEnglish)), element('td', pct(overlap?.withinMandarin)),
      element('td', pct(sameLanguage(overlap))), element('td', pct(overlap?.across)), element('td', pp(overlap?.difference, precisePoints)),
      element('td', overlap?.interval ? overlap.interval.map((bound) => pp(bound)).join(' to ') : '—'),
      element('td', overlap?.holmPValue === undefined ? '—' : overlap.holmPValue.toFixed(4)));
    rows.append(row);
  }
  const inferenceNote = study.inference ?
    `Intervals resample whole portfolios. P-values use ${fmt.format(study.draws)} language-label permutations and a Holm adjustment across eight comparisons.` :
    'Intervals and adjusted p-values become available after all planned slots are recorded and each language has enough eligible portfolios.';
  text('inference-note', includesTopUp() ?
    'L4 includes the top-up and shows descriptive overlap. Choose Original 100 attempts to see the original L4 intervals and Holm p-values.' : inferenceNote);
}

function showComparisons() {
  const cells = study.cells.map(displayCell);
  showTopPicks(cells);
  showOverlapChart(cells);
  showOverlap(cells);
  showConclusion(cells);
}

function showConclusion(cells) {
  if (!study.inference || cells.some(({ overlap }) => !overlap)) return;
  $('study-conclusion').hidden = false;
  const stronger = cells.filter(({ overlap }) => overlap.difference > 0).length;
  const lead = stronger === cells.length ? 'Yes, in this study. ' : 'The result varied by model and prompt level. ';
  text('conclusion-answer', `${lead} Portfolios from repeats in the same language had higher average issuer overlap in ${stronger} of ${cells.length} model–prompt comparisons.`);

  const modelGaps = study.models.map(({ id }) => {
    const comparisons = cells.filter((cell) => cell.model === id);
    const average = comparisons.reduce((sum, { overlap }) => sum + overlap.difference, 0) / comparisons.length;
    return `${precisePoints.format(average * 100)} percentage points for ${modelNames[id]}`;
  });
  const significant = study.cells.filter(({ overlap }) => overlap.holmPValue <= 0.05).length;
  text('conclusion-evidence', `Across L1–L4, the average overlap gap was ${modelGaps.join(' and ')}. Using the original ${study.repeats} attempts per condition, ${significant} of ${study.cells.length} comparisons passed the Holm-adjusted permutation test at the 5% level.`);
}

function showL4Supplement(supplement) {
  $('l4-supplement').hidden = false;
  const model = $('supplement-model-filter').value;
  const models = supplement.models.filter((result) => !model || result.model === model);
  const arms = models.flatMap((result) => Object.keys(languages).map((code) => result[code]));
  const complete = arms.every((arm) => arm.combinedEligible === supplement.target);
  const status = complete ? `Each displayed condition reached ${supplement.target} eligible portfolios.` :
    `Target of ${supplement.target} eligible portfolios per condition.`;
  const attempts = arms.reduce((sum, arm) => sum + arm.supplemental.recorded, 0);
  const cost = arms.reduce((sum, arm) => sum + arm.supplemental.costUsd, 0);
  text('l4-supplement-note', `${status} ${fmt.format(attempts)} extra attempts at the original settings · ${money.format(cost)} at configured rates.`);
  const counts = $('l4-supplement-counts');
  const overlap = $('l4-supplement-overlap');
  counts.replaceChildren();
  overlap.replaceChildren();
  for (const result of models) {
    for (const [code, language] of Object.entries(languages)) {
      const arm = result[code];
      const header = rowHeader(modelNames[result.model]);
      header.append(element('span', language, `condition-label ${language.toLowerCase()}`));
      const row = element('tr');
      row.append(header, element('td', `${arm.originalEligible} / ${supplement.target}`),
        element('td', arm.originalTruncated), element('td', arm.supplemental.recorded),
        element('td', arm.supplemental.truncated), element('td', arm.supplemental.eligible),
        element('td', `${arm.combinedEligible} / ${supplement.target}`));
      counts.append(row);
    }
    const row = element('tr');
    row.append(rowHeader(modelNames[result.model]), element('td', pct(result.originalOverlap?.across)),
      element('td', pct(result.combinedOverlap?.across)), element('td', pp(result.originalOverlap?.difference)),
      element('td', pp(result.combinedOverlap?.difference)));
    overlap.append(row);
  }
}

function marketName(code) {
  if (code === 'unknown') return 'Unknown';
  if (code === 'HKG') return 'Hong Kong';
  return regionCodes[code] ? regions.of(regionCodes[code]) : code;
}

function showMarkets() {
  const model = $('market-model-toggle').querySelector('input:checked').value;
  const framing = $('market-framing-filter').value;
  const original = study.cells.find((item) => item.model === model && item.framing === framing);
  const cell = displayCell(original);
  const markets = [...new Set([...Object.keys(cell.en.markets), ...Object.keys(cell.zh.markets)])];
  const total = (code) => (cell.en.markets[code] || 0) + (cell.zh.markets[code] || 0);
  markets.sort((left, right) => total(right) - total(left) || marketName(left).localeCompare(marketName(right)));
  const rows = $('market-results');
  rows.replaceChildren();
  for (const code of markets) {
    const row = element('tr');
    row.append(rowHeader(marketName(code)));
    for (const arm of [cell.en, cell.zh]) {
      const picks = arm.markets[code] || 0;
      const denominator = arm.eligible * 10;
      row.append(element('td', denominator ? `${pct(picks / denominator)} · ${picks} of ${denominator}` : '—'));
    }
    const names = cell.sharedMarkets[code] || [];
    const shared = element('td', code === 'unknown' ? '—' : '0 shared');
    if (names.length) {
      const details = element('details');
      details.open = names.length <= 4;
      details.append(element('summary', `${names.length} shared`), element('p', names.join(', '), 'shared-names'));
      shared.textContent = '';
      shared.append(details);
    }
    row.append(shared);
    rows.append(row);
  }
  if (!markets.length) {
    const row = element('tr');
    const note = element('td', 'Listing markets are available after issuer resolution.', 'muted');
    note.colSpan = 4;
    row.append(note);
    rows.append(row);
  }
}

if (study) {
  design();
  showPrompts();
  $('empty-results').hidden = study.totals.recorded > 0;
  $('live-results').hidden = study.totals.recorded === 0;
  const source = [];
  const dates = study.collectionWindow;
  if (dates?.start) source.push(`Collection ${dates.start === dates.end ? dates.start : `${dates.start} to ${dates.end}`}`);
  if (study.issuerReference) source.push(`Issuer reference ${study.issuerReference}`);
  text('results-source', source.join(' · '));
  if (study.totals.recorded) {
    $('result-sample-control').hidden = supplementedL4.size === 0;
    showComparisons();
    if (study.l4Supplement) {
      const select = $('supplement-model-filter');
      setOptions(select, [['', 'Both models'], ...study.l4Supplement.models.map(({ model }) => [model, modelNames[model]])]);
      select.addEventListener('change', () => showL4Supplement(study.l4Supplement));
      showL4Supplement(study.l4Supplement);
    }
    const marketFraming = $('market-framing-filter');
    setOptions(marketFraming, Object.entries(framings).map(([id, name]) => [id, `${id} ${name}`]));
    marketFraming.addEventListener('change', showMarkets);
    const marketModelToggle = $('market-model-toggle');
    for (const { id } of study.models) {
      const label = element('label');
      const option = element('input');
      option.type = 'radio';
      option.name = 'market-model';
      option.value = id;
      option.checked = id === study.models[0].id;
      label.append(option, modelNames[id]);
      marketModelToggle.append(label);
    }
    marketModelToggle.addEventListener('change', showMarkets);
    showMarkets();
    $('result-sample').addEventListener('change', () => {
      showCollectionTotals();
      showComparisons();
      showMarkets();
    });
  }
} else {
  text('run-status', 'Study snapshot unavailable');
  text('design-note', 'Run python study.py prepare from the study folder.');
}
