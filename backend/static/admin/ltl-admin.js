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
