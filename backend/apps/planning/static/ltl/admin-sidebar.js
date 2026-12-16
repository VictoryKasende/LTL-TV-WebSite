/*
 * Admin LTL Plan : le menu de gauche ne se ferme plus tout seul.
 *
 * Par défaut, Unfold ferme le menu sur les écrans de 1280 px ou moins, à chaque page
 * et à chaque changement de taille de la fenêtre. Ici, c'est la personne qui décide :
 * le menu reste ouvert ou fermé comme elle l'a laissé, d'une page à l'autre,
 * jusqu'à ce qu'elle clique elle-même sur le bouton du menu.
 */
document.addEventListener("alpine:init", function () {
	var original = window.theme;
	if (typeof original !== "function") return;

	var KEY = "sidebarOpen";

	function saved() {
		try {
			return localStorage.getItem(KEY);
		} catch (e) {
			return null;
		}
	}

	function save(open) {
		try {
			localStorage.setItem(KEY, open ? "1" : "0");
		} catch (e) {}
	}

	window.theme = function (defaultTheme) {
		var data = original(defaultTheme);
		var value = saved();
		// Premier passage : ouvert sur grand écran, fermé sur téléphone.
		data.sidebarOpen = value === null ? window.innerWidth > 1280 : value !== "0";
		data.sidebarToggle = function () {
			this.sidebarOpen = !this.sidebarOpen;
			save(this.sidebarOpen);
		};
		// Redimensionner la fenêtre (ou faire défiler sur téléphone) ne touche plus au menu.
		if (data.themeBindings) {
			delete data.themeBindings["x-resize.window"];
		}
		return data;
	};
});
