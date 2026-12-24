/* Administration LTL TV : comportements communs à toutes les pages.
   - Ctrl K (ou Cmd K sur Mac) : aller à la recherche du menu.
   - Actions sans rechargement (htmx) : jeton CSRF, fenêtre de confirmation,
     messages de confirmation, message d'erreur si l'action échoue. */
(function () {
  document.addEventListener('keydown', function (event) {
    if ((event.ctrlKey || event.metaKey) && !event.altKey && (event.key === 'k' || event.key === 'K')) {
      var field = document.getElementById('nav-filter');
      if (!field) return;
      event.preventDefault();
      field.focus();
      field.select();
    }
  });

  // Zone des messages (en bas à droite), créée une fois par page.
  function toasts() {
    var box = document.getElementById('ltl-toasts');
    if (!box) {
      box = document.createElement('div');
      box.id = 'ltl-toasts';
      box.className = 'ltl-toasts';
      box.setAttribute('aria-live', 'polite');
      document.body.appendChild(box);
    }
    return box;
  }

  function showToast(text, isError) {
    var toast = document.createElement('div');
    toast.className = 'ltl-toast' + (isError ? ' is-error' : '');
    toast.setAttribute('role', isError ? 'alert' : 'status');
    toast.textContent = text;
    toasts().appendChild(toast);
  }

  document.addEventListener('DOMContentLoaded', toasts);

  // Un message disparaît de lui-même à la fin de son animation de sortie.
  document.addEventListener('animationend', function (event) {
    if (event.animationName === 'ltl-toast-out' && event.target.classList.contains('ltl-toast')) {
      event.target.remove();
    }
  });

  // Les requêtes htmx qui modifient quelque chose portent le jeton CSRF de Django.
  document.addEventListener('htmx:configRequest', function (event) {
    var token = document.getElementById('ltl-csrf');
    if (token && event.detail.verb !== 'get') {
      event.detail.headers['X-CSRFToken'] = token.value;
    }
  });

  // Fenêtre de confirmation de l'admin, à la place de celle du navigateur.
  // Un bouton htmx avec data-ltl-confirm (message), data-ltl-confirm-title et
  // data-ltl-confirm-label (texte du bouton) l'ouvre avant d'envoyer sa requête.
  var dialog = null;
  var onConfirm = null;

  function buildDialog() {
    dialog = document.createElement('dialog');
    dialog.className = 'ltl-dialog';
    dialog.setAttribute('aria-labelledby', 'ltl-dialog-title');
    dialog.setAttribute('aria-describedby', 'ltl-dialog-text');
    dialog.innerHTML =
      '<form method="dialog" class="ltl-dialog-box">' +
        '<h2 id="ltl-dialog-title" class="ltl-dialog-title"></h2>' +
        '<p id="ltl-dialog-text" class="ltl-dialog-text"></p>' +
        '<div class="ltl-dialog-actions">' +
          '<button type="submit" value="cancel" class="ltl-dialog-cancel" autofocus>Annuler</button>' +
          '<button type="submit" value="ok" class="ltl-dialog-ok"></button>' +
        '</div>' +
      '</form>';
    // Un clic sur le fond sombre annule.
    dialog.addEventListener('click', function (event) {
      if (event.target === dialog) dialog.close('cancel');
    });
    dialog.addEventListener('close', function () {
      var go = dialog.returnValue === 'ok' && onConfirm;
      var callback = onConfirm;
      onConfirm = null;
      if (go) callback();
    });
    document.body.appendChild(dialog);
  }

  function askConfirm(options, callback) {
    if (!dialog) buildDialog();
    dialog.querySelector('.ltl-dialog-title').textContent = options.title || 'Confirmer ?';
    dialog.querySelector('.ltl-dialog-text').textContent = options.message;
    dialog.querySelector('.ltl-dialog-ok').textContent = options.label || 'Confirmer';
    dialog.returnValue = '';
    onConfirm = callback;
    dialog.showModal();
  }

  document.addEventListener('htmx:confirm', function (event) {
    var elt = event.detail.elt;
    var message = elt && elt.getAttribute('data-ltl-confirm');
    if (!message) return;
    event.preventDefault();
    askConfirm({
      message: message,
      title: elt.getAttribute('data-ltl-confirm-title'),
      label: elt.getAttribute('data-ltl-confirm-label')
    }, function () { event.detail.issueRequest(); });
  });

  // ---------------------------------------------------------------- Listes
  // La liste (#ltl-list, templates/admin/change_list.html) se met à jour sans
  // recharger : recherche, filtres, tri, pages et actions groupées passent par
  // htmx (hx-boost) et seul #ltl-list est remplacé.

  // Les messages Django rendus dans la liste deviennent des messages en bas à droite.
  function flushFlashes(root) {
    (root || document).querySelectorAll('[data-ltl-flashes]').forEach(function (box) {
      Array.prototype.slice.call(box.children).forEach(function (toast) { toasts().appendChild(toast); });
      box.remove();
    });
  }

  // La barre des actions groupées n'apparaît que si des lignes sont cochées.
  function syncBulkbar() {
    var list = document.getElementById('ltl-list');
    var bar = document.getElementById('ltl-bulkbar');
    if (!list || !bar) return;
    var checked = list.querySelectorAll('input.action-select:checked').length;
    bar.classList.toggle('is-visible', checked > 0);
  }

  // Un filtre choisi ouvre la liste filtrée, comme un lien de la liste.
  function openInList(url, from) {
    var list = document.getElementById('ltl-list');
    if (!list || !window.htmx) { window.location.href = url; return; }
    var link = document.createElement('a');
    link.href = url;
    link.hidden = true;
    (from && from.closest('#ltl-list') ? from.parentNode : list).appendChild(link);
    window.htmx.process(link);
    link.click(); // le lien part avec l'ancienne liste quand la nouvelle arrive
  }

  document.addEventListener('change', function (event) {
    var target = event.target;
    if (target.matches && target.matches('select[data-ltl-filter]')) {
      openInList(target.value, target);
    } else if (target.matches && target.matches('input.action-select, #action-toggle')) {
      setTimeout(syncBulkbar, 0);
    }
  });

  // Après chaque mise à jour de la liste : cases à cocher de Django, barre, messages.
  function afterListUpdate() {
    if (window.Actions) {
      var boxes = document.querySelectorAll('tr input.action-select');
      if (boxes.length) window.Actions(boxes);
    }
    syncBulkbar();
    flushFlashes();
  }

  document.addEventListener('DOMContentLoaded', function () {
    syncBulkbar();
    flushFlashes();
  });
  // Retour en arrière : le navigateur remet les cases cochées, la barre suit.
  window.addEventListener('pageshow', function () { setTimeout(syncBulkbar, 0); });

  document.addEventListener('htmx:afterSettle', function (event) {
    if (document.getElementById('ltl-list') && event.detail.target && event.detail.target.id === 'ltl-list') {
      afterListUpdate();
    }
  });

  // « Supprimer » passe par une page de confirmation : on l'ouvre normalement.
  document.addEventListener('htmx:configRequest', function (event) {
    var form = event.detail.elt;
    if (!form || form.id !== 'changelist-form') return;
    var action = form.querySelector('select[name=action]');
    if (action && action.value === 'delete_selected' && event.detail.verb === 'post') {
      event.preventDefault();
      var index = document.createElement('input');
      index.type = 'hidden';
      index.name = 'index';
      index.value = '0';
      form.appendChild(index);
      form.submit();
    }
  });

  // Une réponse qui n'est pas une liste (page de confirmation, fiche…) est
  // affichée en entier, comme sans htmx.
  document.addEventListener('htmx:beforeSwap', function (event) {
    var target = event.detail.target;
    var xhr = event.detail.xhr;
    if (!target || target.id !== 'ltl-list' || !xhr || xhr.status >= 400) return;
    if (xhr.responseText.indexOf('id="ltl-list"') !== -1) return;
    event.detail.shouldSwap = false;
    var verb = event.detail.requestConfig && event.detail.requestConfig.verb;
    if (verb === 'get') {
      window.location.href = xhr.responseURL || window.location.href;
    } else {
      document.open();
      document.write(xhr.responseText);
      document.close();
    }
  });

  // ---------------------------------------------------------------- Menu
  // Le menu garde sa position quand on change de page (sinon il remonte en haut
  // et on ne voit plus où l'on a cliqué) ; la page ouverte reste visible.
  var NAV_SCROLL_KEY = 'ltl-nav-scroll';
  function navBox() { return document.querySelector('.ltl-nav-scroll'); }
  function restoreNavScroll() {
    var box = navBox();
    if (!box) return;
    var saved = null;
    try { saved = window.sessionStorage.getItem(NAV_SCROLL_KEY); } catch (e) { /* stockage bloqué */ }
    if (saved !== null) box.scrollTop = parseInt(saved, 10) || 0;
    var active = box.querySelector('.ltl-nav-page.is-active, .ltl-nav-space.is-active');
    if (active) {
      var r = active.getBoundingClientRect();
      var b = box.getBoundingClientRect();
      if (r.top < b.top || r.bottom > b.bottom) active.scrollIntoView({ block: 'center' });
    }
  }
  function saveNavScroll() {
    var box = navBox();
    if (!box) return;
    try { window.sessionStorage.setItem(NAV_SCROLL_KEY, String(box.scrollTop)); } catch (e) { /* stockage bloqué */ }
  }
  document.addEventListener('DOMContentLoaded', function () {
    restoreNavScroll();
    // Alpine ouvre les espaces juste après : on recale une fois la mise en page faite.
    window.requestAnimationFrame(function () { window.requestAnimationFrame(restoreNavScroll); });
  });
  window.addEventListener('pagehide', saveNavScroll);
  document.addEventListener('click', function (event) {
    if (event.target.closest && event.target.closest('.ltl-nav a')) saveNavScroll();
  });

  // ---------------------------------------------------------------- Fiches
  // Une section repliée (référencement…) s'ouvre seule si elle contient une erreur.
  document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('details.ltl-section-collapsible').forEach(function (box) {
      if (box.querySelector('.errorlist, .errors')) box.open = true;
    });
  });
  // Boutons de sections : on fait défiler jusqu'à la carte, sans changer l'adresse.
  document.addEventListener('click', function (event) {
    var link = event.target.closest && event.target.closest('[data-ltl-section]');
    if (!link) return;
    event.preventDefault();
    var section = document.getElementById(link.getAttribute('data-ltl-section'));
    if (section) {
      if (section.tagName === 'DETAILS') section.open = true;
      var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      section.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' });
    }
  });

  // Ctrl + S (Cmd + S sur Mac) : « Enregistrer et rester » sur la fiche ouverte.
  document.addEventListener('keydown', function (event) {
    if (!(event.ctrlKey || event.metaKey) || event.altKey || (event.key !== 's' && event.key !== 'S')) return;
    var form = document.querySelector('form[data-ltl-form]');
    if (!form) return;
    event.preventDefault();
    var button = form.querySelector('[data-ltl-save-continue]') || form.querySelector('button[name=_save]');
    if (button) {
      formIsSaving = true;
      button.click();
    }
  });

  // « Modifications non enregistrées » dès qu'un champ change ; le navigateur
  // prévient aussi si on quitte la fiche sans enregistrer.
  var formIsDirty = false;
  var formIsSaving = false;
  function markDirty(event) {
    if (!event.isTrusted) return; // les scripts de l'admin qui remplissent un champ ne comptent pas
    var form = event.target.closest && event.target.closest('form[data-ltl-form]');
    if (!form || formIsDirty) return;
    formIsDirty = true;
    var flag = document.querySelector('[data-ltl-dirty]');
    if (flag) flag.hidden = false;
  }
  document.addEventListener('input', markDirty);
  document.addEventListener('change', markDirty);
  document.addEventListener('submit', function (event) {
    if (event.target.matches && event.target.matches('form[data-ltl-form]')) formIsSaving = true;
  });
  window.addEventListener('beforeunload', function (event) {
    if (formIsDirty && !formIsSaving) {
      event.preventDefault();
      event.returnValue = '';
    }
  });

  document.addEventListener('htmx:responseError', function (event) {
    var xhr = event.detail.xhr;
    var text = 'L\u2019action n\u2019a pas pu être faite.';
    if (xhr && xhr.status === 403) text = 'Vous n\u2019avez pas le droit de faire cette action.';
    else if (xhr && xhr.status === 400 && xhr.responseText && xhr.responseText.length < 200) text = xhr.responseText;
    showToast(text, true);
  });

  document.addEventListener('htmx:sendError', function () {
    showToast('Pas de connexion au serveur. Réessayez dans un instant.', true);
  });
})();
