/* Renders an opened envelope: a typed-out letter, then its files (voice memos, tracks, photos, downloads). */
window.HZDRender = {
  esc: s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])),
  blob(f) {
    const bin = atob(f.data), u = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i);
    return URL.createObjectURL(new Blob([u], { type: f.type || 'application/octet-stream' }));
  },
  async type(el, text, speed) {
    el.classList.add('cursor'); el.textContent = '';
    const fast = matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (fast || !speed) { el.textContent = text; el.classList.remove('cursor'); return; }
    let skip = false; const stop = () => { skip = true; }; el.addEventListener('click', stop, { once: true });
    for (let i = 0; i < text.length; i++) {
      if (skip) { el.textContent = text; break; }
      el.textContent += text[i];
      await new Promise(r => setTimeout(r, /[.,!?\n]/.test(text[i]) ? speed * 9 : speed));
    }
    el.classList.remove('cursor');
  },
  async show(target, p, opts = {}) {
    const E = this.esc;
    target.innerHTML = `
      ${p.title ? `<div class="big">${E(p.title)}</div>` : ''}
      ${p.to ? `<div class="note" style="margin-bottom:22px">FOR ${E(p.to).toUpperCase()}${p.sealed_at ? ' · SEALED ' + E(p.sealed_at.slice(0, 10)) : ''}</div>` : ''}
      <div class="letter"></div><div class="files" style="margin-top:28px"></div>`;
    await this.type(target.querySelector('.letter'), p.body || '', opts.speed ?? 18);
    const box = target.querySelector('.files');
    (p.files || []).forEach(f => {
      const url = this.blob(f), d = document.createElement('div'); d.className = 'panel';
      const label = `<h2>${E(f.name)}</h2>`;
      if ((f.type || '').startsWith('audio/')) d.innerHTML = label + `<audio controls src="${url}" style="width:100%"></audio>`;
      else if ((f.type || '').startsWith('video/')) d.innerHTML = label + `<video controls src="${url}" style="width:100%"></video>`;
      else if ((f.type || '').startsWith('image/')) d.innerHTML = label + `<img src="${url}" style="width:100%;display:block">`;
      else d.innerHTML = label;
      d.innerHTML += `<a class="btn ghost" style="margin-top:12px" download="${E(f.name)}" href="${url}">Save file</a>`;
      box.appendChild(d);
    });
  }
};
