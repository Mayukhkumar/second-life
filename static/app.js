const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];

// Assessment: without JavaScript this is one long form, with it one question at a time.
const form = $('[data-stepper]');
if (form) {
  const steps = $$('.step', form), prev = $('[data-prev]', form), next = $('[data-next]', form), send = $('[data-submit]', form);
  let at = 0;
  const show = (i, focus = true) => {
    at = i;
    steps.forEach((s, n) => { s.hidden = n !== i; });
    const last = i === steps.length - 1;
    prev.hidden = i === 0; next.hidden = last; send.hidden = !last;
    $('[data-progress]', form).hidden = false;
    $('[data-step-label]', form).textContent = last ? 'Last step: batch details' : `Question ${i + 1} of ${steps.length - 1}`;
    $('progress', form).value = i + 1;
    if (focus) $('input', steps[i]).focus();
  };
  const valid = () => $$('input', steps[at]).every(i => i.reportValidity());
  next.onclick = () => valid() && show(at + 1);
  prev.onclick = () => show(at - 1);
  // Enter moves to the next question instead of submitting a half-filled form.
  form.addEventListener('keydown', e => {
    if (e.key === 'Enter' && e.target.matches('input') && at < steps.length - 1) { e.preventDefault(); next.click(); }
  });
  show(0, false);

  const detect = $('[data-detect]', form);
  if (detect) {
    const pick = $('input', detect), note = $('[data-detect-note]', detect);
    detect.hidden = false;
    pick.onchange = async () => {
      const photo = pick.files[0];
      if (!photo) return;
      const body = new FormData();
      body.append('csrf', form.csrf.value);
      body.append('photo', photo);
      pick.disabled = true;
      note.textContent = 'Looking at your photo. This can take up to a minute...';
      try {
        const reply = await fetch(detect.dataset.detect, { method: 'POST', body });
        const found = reply.ok ? await reply.json() : { error: 'That photo could not be checked. Use a JPG, PNG or WebP.' };
        if (found.error) note.textContent = `${found.error} Choose the material yourself below.`;
        else if (!found.shows_material) note.textContent = 'No building material found in that photo. Try another one, or choose below.';
        else {
          $(`input[name=material][value=${found.material}]`, form).checked = true;
          note.textContent = `Looks like ${found.label} (${found.confidence} confidence). ${found.summary} Change it below if that is wrong.`;
          const keep = new DataTransfer();
          keep.items.add(photo);
          input.files = keep.files;
          input.onchange();
        }
      } catch { note.textContent = 'AI could not be reached. Choose the material yourself below.'; }
      pick.disabled = false;
    };
  }

  const input = $('[data-photos]', form), box = $('[data-previews]', form);
  input.onchange = () => {
    const max = +input.dataset.photos;
    input.setCustomValidity(input.files.length > max ? `Choose at most ${max} photos.` : '');
    input.reportValidity();
    $$('img', box).forEach(i => URL.revokeObjectURL(i.src));
    box.replaceChildren(...[...input.files].slice(0, max).map(f => Object.assign(new Image(), { src: URL.createObjectURL(f), alt: f.name })));
  };
}

const kind = $('[data-kind]');
if (kind) {
  const sync = () => { const w = $('[data-worker]'); w.hidden = w.disabled = kind.value !== 'worker'; };
  kind.onchange = sync;
  sync();
}

const locate = $('[data-locate]');
if (locate) {
  const f = locate.form, note = $('[data-locate-note]');
  locate.onclick = () => {
    note.textContent = 'Finding you...';
    navigator.geolocation.getCurrentPosition(p => {
      f.lat.value = p.coords.latitude.toFixed(2);
      f.lon.value = p.coords.longitude.toFixed(2);
      note.textContent = 'Location added. Save the form to use it.';
    }, () => { note.textContent = 'Your browser did not share a location. We will use your city.'; });
  };
  f.city.addEventListener('change', () => { f.lat.value = f.lon.value = ''; });
}

// Chat: fetch the page again every few seconds while it is on screen and swap in new messages.
const chat = $('[data-chat]');
if (chat) {
  chat.scrollTop = chat.scrollHeight;
  // shortcut: polling, move to a push connection if many people chat at once
  setInterval(async () => {
    if (document.hidden) return;
    try {
      const reply = await fetch(location.pathname);
      if (!reply.ok || reply.redirected) return;
      const fresh = $('[data-chat]', new DOMParser().parseFromString(await reply.text(), 'text/html'));
      if (fresh.innerHTML === chat.innerHTML) return;
      const atEnd = chat.scrollHeight - chat.scrollTop - chat.clientHeight < 40;
      chat.innerHTML = fresh.innerHTML;
      if (atEnd) chat.scrollTop = chat.scrollHeight;
    } catch { /* offline for a moment, the next round tries again */ }
  }, 8000);
}

$$('[data-fill]').forEach(b => { b.onclick = () => { const t = $('#description'); t.value = b.dataset.fill; t.focus(); }; });
document.addEventListener('click', e => { const b = e.target.closest('[data-confirm]'); if (b && !confirm(b.dataset.confirm)) e.preventDefault(); });
$$('[data-print]').forEach(b => { b.onclick = () => print(); });
$$('form[data-busy]').forEach(f => f.addEventListener('submit', () => {
  const b = $$('button', f).findLast(x => x.type === 'submit');
  b.dataset.label = b.textContent;
  b.disabled = true;
  b.textContent = f.dataset.busy + '...';
}));
// The browser may restore the page from memory on Back, with the button still disabled.
addEventListener('pageshow', () => $$('button[data-label]').forEach(b => { b.disabled = false; b.textContent = b.dataset.label; }));
