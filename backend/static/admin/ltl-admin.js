/* Administration LTL TV : petits raccourcis clavier.
   Ctrl K (ou Cmd K sur Mac) : aller à la recherche du menu. */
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
})();
