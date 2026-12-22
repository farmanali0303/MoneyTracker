// MoneyTracker topbar script
document.addEventListener('DOMContentLoaded', function() {
    // Simple active link highlighting
    var links = document.querySelectorAll('.topbar a');
    var currentPath = window.location.pathname;
    links.forEach(function(link) {
        if (link.getAttribute('href') === currentPath || 
            (currentPath === '/' && link.getAttribute('href') === '/')) {
            link.style.fontWeight = 'bold';
        }
    });
});