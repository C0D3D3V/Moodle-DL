{
const D = window.DESIGN;
const { pages, decisions, open: later } = D.texts;
const escape = text => String(text).replace(/[&<>"']/g, sign => `&#${sign.charCodeAt()};`);
const icon = name => D.icons[name].replace('<svg', '<svg class="icon" aria-hidden="true"');
const list = items => `<ul class="rules">${items.map(item => `<li>${escape(item)}</li>`).join('')}</ul>`;
const THEMES = { light: 'Light', dark: 'Dark', contrast: 'High contrast' };
const LANGUAGES = { en: 'English', de: 'German' };
const SIZES = { wide: '1080 x 720', small: '800 x 600', dialog: 'Normal font', large: '800 x 600, font 200 %' };
const ICONS = { overview: 'landmark', login: 'log-in', download: 'download', courses: 'graduation-cap', settings: 'settings', notifications: 'bell', dialogs: 'info', style: 'sliders-horizontal', mails: 'mail', words: 'languages', accessibility: 'eye', decisions: 'list-checks' };
const chosen = { theme: matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light', language: 'en', size: 'wide', state: {}, mail: 'news', scheme: 'light' };

// One file holds the pictures of a state in all themes. The box shows one of them.
function shot(state, language, size, theme, alt, lazy) {
  const { file, sheet, width, height, tops } = D.pictures[state][language][size];
  const top = tops[theme] ?? Object.values(tops)[0];
  return `<div class="shot" style="max-width:${width}px;aspect-ratio:${width}/${height}"><img src="${file}" alt="${escape(alt)}" ${lazy ? 'loading="lazy"' : ''} style="width:${100 * sheet / width}%;top:${-100 * top / height}%"></div>`;
}

function choice(name, legend, options, value, allowed = Object.keys(options)) {
  return `<fieldset><legend>${legend}</legend><div class="choice">${Object.entries(options).map(([key, label]) =>
    `<label><input type="radio" id="${name}-${key}" name="${name}" value="${key}"${key === value ? ' checked' : ''}${allowed.includes(key) ? '' : ' disabled'}><span>${label}</span></label>`).join('')}</div></fieldset>`;
}

function programPage(page) {
  const state = page.states.find(({ id }) => id === chosen.state[page.id]) || page.states[0];
  const sheets = D.pictures[state.id][chosen.language];
  const sizes = Object.fromEntries(Object.entries(SIZES).filter(([key]) => sheets[key]));
  if (sheets.dialog) sizes.large = 'Font 200 %';
  const size = sheets[chosen.size] ? chosen.size : Object.keys(sizes)[0];
  const themes = Object.keys(sheets[size].tops);
  const theme = themes.includes(chosen.theme) ? chosen.theme : themes[0];
  return `<h1>${escape(page.title)}</h1><p>${escape(page.text)}</p>
    <div class="bar"><div><label for="state">State</label><select id="state">${page.states.map(({ id, title }) => `<option value="${id}"${id === state.id ? ' selected' : ''}>${escape(title)}</option>`).join('')}</select></div>
    ${choice('theme', 'Theme', THEMES, theme, themes)}${choice('language', 'Language', LANGUAGES, chosen.language)}${choice('size', 'Window', sizes, size)}</div>
    <figure><div class="stage">${shot(state.id, chosen.language, size, theme, state.shows)}</div><figcaption>${escape(state.shows)}${themes.length === 1 ? ' With a large font only the light theme is shown.' : ''}</figcaption></figure>
    <h2>What was decided, and why</h2>${list(page.rules)}`;
}

function overview() {
  return `<h1>How Moodle-DL looks, and why</h1>
    <p>All pictures come from the program itself, made by a script on an invented Moodle. So this book shows what exists, not what is planned. It is made again after every change.</p>
    <p class="muted small">Made on ${D.made.on} from commit ${D.made.commit} with Qt ${D.made.qt}.</p>
    <div class="overview">${pages.map(page => `<a href="#${page.id}">${shot(page.states[0].id, chosen.language, Object.keys(D.pictures[page.states[0].id][chosen.language])[0], chosen.theme, '', true)}<b>${escape(page.title)}</b><span class="muted">${page.states.length} states</span></a>`).join('')}</div>
    <h2>Principles</h2>${list([
      'Ask what the student wants to do, not what the setting is called.',
      'One main button per page. The page says what comes next.',
      'Consequences are visible before the click. Background opens on demand.',
      'What is rare stands later, but nothing is hidden behind a hover, a right click or a key.',
      'A state is an icon and a word, never only a colour.',
      'Things move only after an action of the user.',
      'An error says what happened, what stays safe and what to do next.'])}
    <h2>Not there yet</h2><div class="scroll"><table><tbody>${later.map(entry => `<tr><td><code>${entry.ticket}</code></td><td><b>${escape(entry.title)}</b><br>${escape(entry.text)}</td></tr>`).join('')}</tbody></table></div>`;
}

const USES = { background: 'ground of a page', side: 'navigation, heads of tables', surface: 'cards, fields, lists', ink: 'text', muted: 'explanations', line: 'lines between things, no meaning', control: 'edge of a control', accent: 'main button, chosen entry, links', on_accent: 'text on the accent', soft: 'ticked and chosen rows', focus: 'edge of the control with the focus', success: 'done, on', warning: 'changed, not available, seen by teachers', error: 'failed, deletes something', info: 'new, info icon', welcome: 'left side of the login', on_welcome: 'text on it' };

function style() {
  const swatch = value => value.startsWith('#') ? `<span class="swatch" style="background:${value}"></span><code>${value}</code>` : `<code>${value}</code>`;
  const names = Object.keys(D.colors.light.values).filter(name => name !== 'pictures' && name !== 'edge');
  const points = D.type.points;
  const lowest = name => `${D.colors[name].text.value.toFixed(1)} : 1 for text, ${D.colors[name].controls.value.toFixed(1)} : 1 for controls`;
  return `<h1>Colours, type, spacing and icons</h1><p>Everything here is read from <code>gui/theme.py</code> and the folder with the icons. No page of the program has a colour or a size of its own.</p>
    <h2>Colours</h2><p>Lowest contrast: light ${lowest('light')}. Dark ${lowest('dark')}. Needed are 4.5 : 1 and 3 : 1. High contrast takes the colours that the user chose in the system. The third column is an example.</p>
    <div class="scroll"><table><thead><tr><th>Role</th><th>Light</th><th>Dark</th><th>High contrast</th></tr></thead><tbody>${names.map(name => `<tr><td><b>${name.replaceAll('_', ' ')}</b><br><span class="muted small">${USES[name] || 'ground of such a message'}</span></td>${['light', 'dark', 'contrast'].map(theme => `<td>${swatch(D.colors[theme].values[name])}</td>`).join('')}</tr>`).join('')}</tbody></table></div>
    <h2>Type</h2><p>The font is the one of the system and grows with it. The pictures use ${D.type.font} ${points} pt. Names, buttons and labels are bold, explanations are not.</p>
    ${Object.entries(D.type.factors).map(([name, factor]) => `<p style="font-size:${(16 * factor).toFixed(1)}px;line-height:1.25;font-weight:${name === 'small' ? 400 : 700}">${name[0].toUpperCase() + name.slice(1)} <span class="muted small" style="font-weight:400">x ${factor}</span></p>`).join('')}
    <h2>Spacing</h2><div class="scroll"><table><tbody>${Object.entries(D.spaces).map(([name, pixels]) => `<tr><td><code>${name}</code></td><td>${pixels} px</td><td style="width:45%">${pixels > 200 ? 'a form is never wider' : `<div class="space" style="width:${pixels}px"></div>`}</td></tr>`).join('')}</tbody></table></div>
    <h2>Icons</h2>${list(['Lucide, licence ISC, one line width, drawn in a colour of the theme.', 'Beside a text an icon is as high as the line, at least 18 px. It grows with the font.', 'An icon alone always has a name for screen readers and a tooltip.', 'Services get a generic icon and never their logo.'])}
    <p class="muted small">Size compared with an icon beside a text: ${Object.entries(D.iconFactors).map(([name, factor]) => `${name.toLowerCase().replaceAll('_', ' ')} x ${factor}`).join(', ')}.</p>
    <ul class="icons">${Object.keys(D.icons).map(name => `<li>${icon(name)}${name}</li>`).join('')}</ul>`;
}

const MAILS = { news: 'New files', post: 'A post', failed: 'Failed files', error: 'A run stopped' };
function mails() {
  const mail = D.mails.find(({ kind, language }) => kind === chosen.mail && language === chosen.language);
  const row = ground => `<div class="ground ${ground}">${D.appIcons.map(size => `<figure><img src="icons/moodle-dl-${size}.png" width="${Math.min(size, 128)}" height="${Math.min(size, 128)}" alt=""></figure>`).join('')}</div>`;
  return `<h1>Program icon and mails</h1><p>The ribbon stands for something that you keep. It has the teal of the program and is drawn anew for 16, 24, 32 and 48 px, so that it stays clear.</p>
    <div class="app">${row('on-light')}${row('on-dark')}</div><p class="muted small">Sizes: ${D.appIcons.join(', ')} px. From 128 px on they are shown at 128 px.</p>
    <h2>Mails</h2><p>These are mails of the program, written by the same code as the real ones. The subject says the most important thing, the reason and the next step come first.</p>
    <div class="bar">${choice('mail', 'Mail', MAILS, chosen.mail)}${choice('language', 'Language', LANGUAGES, chosen.language)}${choice('scheme', 'Mail program', { light: 'Light', dark: 'Dark' }, chosen.scheme)}</div>
    <p><b>Subject:</b> ${escape(mail.subject)}</p><iframe title="${escape(mail.subject)}" src="mails/${chosen.mail}-${chosen.language}-${chosen.scheme}.html"></iframe>`;
}

function words() {
  return `<h1>Texts and words</h1><p>The German words come from the catalog of the program.</p>${list([
      'Short sentences in plain language. The user is addressed with "you", in German with "du".',
      'A button says what it does. Three dots mean that a question follows.',
      'A sentence with a consequence is always visible. Reasons and examples open behind the info icon.',
      'An error names the reason and the next step. Technical details come last.'])}
    ${D.words.map(group => `<h2>${escape(group.title)}</h2><p>${escape(group.rule)}</p><div class="scroll"><table><thead><tr><th>English</th><th>German</th></tr></thead><tbody>${group.words.map(([english, german]) => `<tr><td>${escape(english)}</td><td lang="de">${escape(german)}</td></tr>`).join('')}</tbody></table></div>`).join('')}`;
}

function accessibility() {
  return `<h1>Accessibility</h1><p>The aim is WCAG 2.2 AA, as far as it fits a desktop program. Tests check it in rendered pictures and with the information that Qt gives to screen readers.</p>
    ${list([
      'Everything works with the keyboard. Lists are one stop of Tab, the arrow keys lead through them.',
      'The control with the focus has an edge of 3 px. The focus is never lost when something disappears.',
      'Every control has a name and says its state. New states are read out without moving the focus.',
      'Text has a contrast of at least 4.5 : 1, controls and icons 3 : 1, also below the mouse and with the focus.',
      'Click targets are at least 24 x 24 px.',
      'At 800 x 600 with a font of 200 % nothing is cut and no page scrolls sideways.',
      'High contrast uses only the colours of the system. Icons, words and edges carry what colours say otherwise.',
      'Moving bars stand still if the system asks for less motion.'])}
    <h2>Keys</h2><div class="scroll"><table><tbody>${[['Alt+1 to Alt+4', 'Download, Courses, Settings, Notifications'], ['F5', 'scan'], ['Ctrl+D', 'start the download'], ['Ctrl+S', 'save the page or the open channel'], ['Ctrl+A', 'tick all files of a list'], ['Space', 'tick the current file, or stop skipping it'], ['Escape', 'close an explanation, then the dialog']].map(([key, use]) => `<tr><td><code>${key}</code></td><td>${use}</td></tr>`).join('')}</tbody></table></div>
    <h2>High contrast</h2><div class="stage">${shot('ticked-file', chosen.language, 'wide', 'contrast', 'The download page in white, black and cyan. The ticked file has a filled box.', true)}</div>
    <h2>Font at 200 percent, 800 x 600</h2><div class="stage">${shot('notifications-paused', chosen.language, 'large', 'light', 'The page Notifications with a large font. One field stands in place of the list of channels.', true)}</div>
    <h2>Not checked yet</h2><p>A pass with a real screen reader (Orca, NVDA, VoiceOver), and the native high contrast mode of Windows.</p>`;
}

function decided() {
  return `<h1>Decisions</h1><p>What was decided for the whole program. The rules of a single page stand on that page.</p><div class="scroll"><table><tbody>${decisions.map(entry => `<tr><td><time>${entry.date}</time></td><td><b>${escape(entry.title)}</b><br>${escape(entry.reason)}</td></tr>`).join('')}</tbody></table></div>`;
}

const extra = { style: ['Colours and icons', style], mails: ['Icon and mails', mails], words: ['Texts and words', words], accessibility: ['Accessibility', accessibility], decisions: ['Decisions', decided] };
const views = { overview: ['Overview', overview], ...Object.fromEntries(pages.map(page => [page.id, [page.title, () => programPage(page)]])), ...extra };
const main = document.getElementById('content');
const current = () => (views[location.hash.slice(1)] ? location.hash.slice(1) : 'overview');

function show() {
  const id = current();
  const link = key => `<a href="#${key}"${key === id ? ' aria-current="page"' : ''}>${icon(ICONS[key])}<span>${views[key][0]}</span></a>`;
  document.getElementById('navigation').innerHTML = `<div>${link('overview')}<h2>The program</h2>${pages.map(page => link(page.id)).join('')}<h2>Rules</h2>${Object.keys(extra).map(link).join('')}</div>`;
  main.innerHTML = views[id][1]();
  document.querySelector('#navigation [aria-current]').scrollIntoView({ block: 'nearest', inline: 'nearest' });
}

main.addEventListener('change', ({ target }) => {
  if (target.id === 'state') chosen.state[current()] = target.value;
  else chosen[target.name] = target.value;
  const { id } = target;
  show();
  document.getElementById(id)?.focus({ preventScroll: true });
});
addEventListener('hashchange', () => {
  if (location.hash === '#content') return;
  show();
  scrollTo(0, 0);
});
show();
}
