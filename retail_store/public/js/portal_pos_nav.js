// Add register screens under Point of Sale in the staff portal sidebar.
(function () {
  function add() {
    var links = document.querySelectorAll('.web-sidebar a');
    var pos = null;
    links.forEach(function (a) {
      var href = a.getAttribute('href') || '';
      if (a.textContent.trim() === 'Point of Sale' || href.indexOf('point-of-sale') !== -1) pos = a;
    });
    if (!pos || pos.parentElement.querySelector('.rs-pos-sub')) return;
    pos.setAttribute('href', '/register?view=sell');
    var box = document.createElement('div');
    box.className = 'rs-pos-sub';
    [
      ['Sell', '/register?view=sell'],
      ['Open/Close register', '/register?view=open'],
      ['Cash management', '/register?view=cash'],
      ['Sales history', '/register?view=history'],
      ['Catalog', '/catalog'],
      ['Customer display', '/register-display']
    ].forEach(function (item) {
      var a = document.createElement('a');
      a.href = item[1];
      a.textContent = item[0];
      if (item[1] === '/register-display') a.target = '_blank';
      box.appendChild(a);
    });
    pos.parentElement.appendChild(box);

    var side = document.querySelector('.sidebar-column');
    if (side && !document.querySelector('.rs-sidebar-toggle')) {
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'btn btn-default btn-sm rs-sidebar-toggle';
      btn.textContent = 'Menu';
      btn.onclick = function () { side.classList.toggle('rs-sidebar-open'); };
      var main = document.querySelector('.main-column') || document.body;
      main.insertBefore(btn, main.firstChild);
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', add); else add();
})();
