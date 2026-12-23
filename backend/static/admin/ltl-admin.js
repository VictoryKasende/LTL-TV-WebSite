/* Administration LTL TV : comportements communs à toutes les pages.
   - Ctrl K (ou Cmd K sur Mac) : aller à la recherche du menu.
   - Actions sans rechargement (htmx) : jeton CSRF, messages de confirmation,
     message d'erreur si l'action échoue. */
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
