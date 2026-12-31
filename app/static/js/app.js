// PrUnderground JavaScript

// ========================================
// Embed Mode Detection (rPrUn iframe)
// ========================================

/**
 * Check if we're running in embed mode inside an iframe
 * Embed mode is triggered by ?embed=1 URL parameter
 */
function isEmbedMode() {
    return window.self !== window.top &&
           new URLSearchParams(window.location.search).get('embed') === '1';
}

// Show spinner during page loads (navigation, form submits)
function showSpinner() {
    document.body.classList.add('loading');
}

// Display flags a page passes on to the pages it links to; mirrors
// DISPLAY_FLAG_NAMES and DISPLAY_FLAG_VALUES in app/display_flags.py.
var DISPLAY_FLAG_NAMES = ['embed', 'narrow', 'chrome'];

/**
 * `url` (a URL object) with this page's display flags added. A flag the URL
 * already sets itself wins, as in with_display_flags() on the server.
 */
function withDisplayFlags(url) {
    var current = new URLSearchParams(window.location.search);
    DISPLAY_FLAG_NAMES.forEach(function(name) {
        var value = current.get(name);
        if ((value === '0' || value === '1') && !url.searchParams.has(name)) {
            url.searchParams.set(name, value);
        }
    });
    return url;
}

/**
 * The link this click navigates with, or null when the browser should handle
 * the click itself: a modified or non-primary click (new tab, new window),
 * a link that opens elsewhere or downloads, a non-web scheme (mailto: etc.),
 * a jump to an anchor on this same page, or a link HTMX drives.
 */
function navigatingLink(e) {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) {
        return null;
    }
    var link = e.target.closest('a[href]');
    if (!link) return null;
    if (link.hasAttribute('download') || (link.target && link.target !== '_self')) return null;
    if (link.protocol !== 'http:' && link.protocol !== 'https:') return null;
    if (link.matches('[hx-get], [hx-post], [hx-put], [hx-patch], [hx-delete]')) return null;
    var samePage = link.origin === window.location.origin &&
                   link.pathname === window.location.pathname &&
                   link.search === window.location.search;
    if (samePage && link.hash) return null;
    return link;
}

// Show the spinner for page navigation by link. In embed mode, ask the
// parent window to navigate instead (pru:navigate); same-site links carry
// the display flags so the next page stays embedded.
document.addEventListener('click', function(e) {
    var link = navigatingLink(e);
    if (!link) return;

    var isInternal = link.origin === window.location.origin;

    if (isEmbedMode()) {
        e.preventDefault();

        var target = isInternal ? withDisplayFlags(new URL(link.href)) : new URL(link.href);
        var message = {
            type: 'pru:navigate',
            path: isInternal ? target.pathname + target.search : null,
            url: target.href
        };

        if (!isInternal) {
            message.external = true;
        }

        // '*' because the page does not know which of the allowed embedding
        // origins (app/csrf.py ALLOWED_EMBED_ORIGINS) its parent is.
        window.parent.postMessage(message, '*');
    } else if (isInternal) {
        showSpinner();
    }
});

// ========================================
// Navigation menu (narrow layouts)
// ========================================

/**
 * The hamburger button opens and closes the menu by its aria-expanded,
 * which the stylesheet reads. Escape closes an open menu and puts focus
 * back on the button.
 */
document.addEventListener('DOMContentLoaded', function() {
    var toggle = document.querySelector('.nav-toggle');
    if (!toggle) return;

    function isOpen() {
        return toggle.getAttribute('aria-expanded') === 'true';
    }

    toggle.addEventListener('click', function() {
        toggle.setAttribute('aria-expanded', isOpen() ? 'false' : 'true');
    });

    document.addEventListener('keydown', function(e) {
        if (e.key === 'Escape' && isOpen()) {
            toggle.setAttribute('aria-expanded', 'false');
            toggle.focus();
        }
    });
});

// Trigger spinner on form submissions
document.addEventListener('submit', function(e) {
    // The contract dialog copies text and stays on the page.
    if (e.target.id === 'contract-form') return;
    showSpinner();
});

// HTMX support (if used)
document.addEventListener('htmx:beforeRequest', function() {
    document.body.classList.add('loading');
});

document.addEventListener('htmx:afterRequest', function() {
    document.body.classList.remove('loading');
});

// Format numbers according to user's locale
function formatLocaleNumbers() {
    const formatter = new Intl.NumberFormat(undefined, {
        maximumFractionDigits: 2
    });

    document.querySelectorAll('[data-locale-number]').forEach(el => {
        const num = parseFloat(el.dataset.localeNumber);
        if (!isNaN(num)) {
            const suffix = el.dataset.localeSuffix || '';
            el.textContent = formatter.format(num) + suffix;
        }
    });
}

document.addEventListener('DOMContentLoaded', function() {
    // Format numbers on page load
    formatLocaleNumbers();

    // Auto-uppercase material ticker inputs
    const tickerInputs = document.querySelectorAll('input[name="material_ticker"]');
    tickerInputs.forEach(input => {
        input.addEventListener('input', function() {
            this.value = this.value.toUpperCase();
        });
    });

    // Auto-uppercase location inputs (optional, planets are usually caps)
    const locationInputs = document.querySelectorAll('input[name="location"]');
    locationInputs.forEach(input => {
        input.addEventListener('blur', function() {
            // Capitalize first letter of each word
            this.value = this.value.replace(/\b\w/g, l => l.toUpperCase());
        });
    });

    // Announce ready state to parent if in embed mode
    if (isEmbedMode()) {
        window.parent.postMessage({
            type: 'pru:ready',
            path: window.location.pathname + window.location.search,
            url: window.location.href
        }, '*');
    }
});

// Re-format and re-style after HTMX content swaps
document.addEventListener('htmx:afterSwap', function() {
    formatLocaleNumbers();
    // Re-apply tile style to newly loaded content (e.g., quick add chips)
    applyTileStyle(getTileStyle());
});

// ========================================
// Dialogs: bundle detail and contract (browse, profile)
// ========================================

/*
 * A View or Contract button loads its dialog into #modal-container with
 * HTMX. Once it is in, focus moves to the dialog's close button and Tab is
 * kept inside the dialog. Escape, the close button or a click on the
 * backdrop empties the container and returns focus to that button.
 */
var modalTrigger = null;

function closeModal() {
    var container = document.getElementById('modal-container');
    if (!container || !container.firstElementChild) return;
    container.innerHTML = '';
    if (modalTrigger && document.contains(modalTrigger)) {
        modalTrigger.focus();
    }
    modalTrigger = null;
}

function modalFocusables(dialog) {
    return Array.prototype.filter.call(
        dialog.querySelectorAll('a[href], button, input, select, textarea, [tabindex]:not([tabindex="-1"])'),
        function(el) { return !el.disabled && el.getClientRects().length > 0; }
    );
}

document.addEventListener('htmx:beforeRequest', function(e) {
    if (e.detail.target && e.detail.target.id === 'modal-container') {
        modalTrigger = e.detail.elt;
    }
});

document.addEventListener('htmx:afterSwap', function(e) {
    if (e.detail.target.id !== 'modal-container') return;
    var close = e.detail.target.querySelector('.modal-close');
    if (close) close.focus();
});

document.addEventListener('click', function(e) {
    if (!e.target.closest('#modal-container')) return;
    // The backdrop is the overlay itself, not anything inside the dialog.
    if (e.target.closest('.modal-close') || e.target.classList.contains('modal-overlay')) {
        closeModal();
    }
});

document.addEventListener('keydown', function(e) {
    var dialog = document.querySelector('#modal-container [role="dialog"]');
    if (!dialog) return;
    if (e.key === 'Escape') {
        closeModal();
        return;
    }
    if (e.key !== 'Tab') return;
    var focusables = modalFocusables(dialog);
    if (focusables.length === 0) return;
    var first = focusables[0];
    var last = focusables[focusables.length - 1];
    if (e.shiftKey && (document.activeElement === first || !dialog.contains(document.activeElement))) {
        e.preventDefault();
        last.focus();
    } else if (!e.shiftKey && (document.activeElement === last || !dialog.contains(document.activeElement))) {
        e.preventDefault();
        first.focus();
    }
});

// ========================================
// Copy-to-Clipboard (Seller Contact)
// ========================================

/**
 * Tell screen reader users about a change they cannot see, through the
 * polite live region in base.html. The region is emptied first so the same
 * message ("Copied") is announced again on the next copy.
 */
function announce(message) {
    var region = document.getElementById('live-status');
    if (!region) return;
    region.textContent = '';
    setTimeout(function() {
        region.textContent = message;
    }, 50);
}

/**
 * Copy text to clipboard and show brief "copied" feedback on the button,
 * announced to screen readers too.
 * Used by data-copy buttons on seller contact info.
 */
document.addEventListener('click', function(e) {
    var btn = e.target.closest('.copy-btn');
    if (!btn) return;

    var text = btn.getAttribute('data-copy');
    if (!text) return;

    navigator.clipboard.writeText(text).then(function() {
        btn.classList.add('copied');
        announce('Copied');
        setTimeout(function() {
            btn.classList.remove('copied');
        }, 1500);
    });
});

// ========================================
// Contract dialog (partials/contract_modal.html)
// ========================================

/**
 * Rebuild the contract text and the summary line from the dialog's fields.
 * The keys are those Refined PrUn's contract draft import reads; one it
 * would have to guess (location, currency) is left out, not sent empty.
 */
function updateContract(form) {
    var quantity = document.getElementById('contract-quantity');
    var price = document.getElementById('contract-price');
    var days = document.getElementById('contract-days');
    var output = document.getElementById('contract-json');
    var summary = document.getElementById('contract-summary');

    var problem = [
        [quantity, 'Enter a quantity: a whole number, 1 or more.'],
        [price, 'Enter a price per unit, with at most two decimals.'],
        [days, 'Enter the days to fulfil, from 1 to 99.']
    ].find(function(check) { return !check[0].checkValidity(); });
    if (problem) {
        output.value = '';
        summary.textContent = problem[1];
        return;
    }

    var contract = { type: 'BUY' };
    if (form.dataset.currency) contract.currency = form.dataset.currency;
    if (form.dataset.location) contract.location = form.dataset.location;
    contract.deadline = Number(days.value);
    contract.materials = [{
        ticker: form.dataset.ticker,
        amount: Number(quantity.value),
        price: Number(price.value)
    }];
    output.value = JSON.stringify(contract);

    var total = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 })
        .format(Number(quantity.value) * Number(price.value));
    var text = 'Total: ' + total + (form.dataset.currency ? ' ' + form.dataset.currency : '');
    // A warning, not a block: the figure may be old, and sellers restock.
    if (form.dataset.available && Number(quantity.value) > Number(form.dataset.available)) {
        text += '. More than the seller has listed.';
    }
    summary.textContent = text;
}

document.addEventListener('input', function(e) {
    var form = e.target.closest('#contract-form');
    if (form) updateContract(form);
});

// The browser has already checked the fields when submit fires.
document.addEventListener('submit', function(e) {
    if (e.target.id !== 'contract-form') return;
    e.preventDefault();
    updateContract(e.target);

    var output = document.getElementById('contract-json');
    var summary = document.getElementById('contract-summary');
    var copied = navigator.clipboard
        ? navigator.clipboard.writeText(output.value)
        : Promise.reject(new Error('no clipboard access'));
    copied.then(function() {
        summary.textContent = 'Copied. Paste it into your contract draft.';
    }).catch(function() {
        // Refused, for example by the page this one is embedded in.
        output.focus();
        output.select();
        summary.textContent = 'Your browser blocked the copy. The text is selected: copy it yourself.';
    });
});

// ========================================
// Theme Switching (Color Palette)
// ========================================

/**
 * Get the current color palette from DOM attribute (set by server or localStorage fallback)
 */
function getTheme() {
    return document.documentElement.getAttribute('data-theme') || 'refined-prun';
}

/**
 * Set the color palette and persist to server (falls back to localStorage for unauthenticated users)
 */
function setTheme(theme) {
    document.documentElement.setAttribute('data-theme', theme);

    // Update theme selector UI if present
    updateThemeSelector(theme);
    // Update live preview
    updateLivePreview();

    // Save to server (falls back to localStorage on failure/401)
    saveThemePreference('color_palette', theme);
}

/**
 * Update theme selector UI to show selected state
 */
function updateThemeSelector(theme) {
    // UI theme options share the palette-option class for layout but are
    // handled by the UI theme code.
    const paletteOptions = document.querySelectorAll('.palette-option:not(.ui-theme-option)');
    paletteOptions.forEach(function(option) {
        const input = option.querySelector('input[type="radio"]');
        if (input && input.value === theme) {
            option.classList.add('selected');
            input.checked = true;
        } else {
            option.classList.remove('selected');
            if (input) input.checked = false;
        }
    });
}

/**
 * Initialize theme selector on page load. Listens for 'change' on the radios
 * so mouse, touch and arrow keys all select a palette.
 */
function initThemeSelector() {
    // Palette options (not the UI theme options, see updateThemeSelector)
    document.querySelectorAll('.palette-option:not(.ui-theme-option) input[type="radio"]').forEach(function(input) {
        input.addEventListener('change', function() {
            setTheme(input.value);
        });
    });

    // Initialize UI with current theme
    const currentTheme = getTheme();
    updateThemeSelector(currentTheme);
}

// ========================================
// UI Theme (site colours, presets from app/themes.py)
// ========================================

/**
 * Get the current UI theme id (set by the inline script in base.html)
 */
function getUiTheme() {
    return document.documentElement.getAttribute('data-ui-theme');
}

/**
 * Apply a UI theme immediately (live preview) and persist it
 */
function setUiTheme(themeId) {
    document.documentElement.setAttribute('data-ui-theme', themeId);
    updateUiThemeSelector(themeId);
    saveThemePreference('ui_theme', themeId);
}

/**
 * Show which UI theme option is selected
 */
function updateUiThemeSelector(themeId) {
    document.querySelectorAll('.ui-theme-option').forEach(function(option) {
        var input = option.querySelector('input[type="radio"]');
        var selected = input.value === themeId;
        option.classList.toggle('selected', selected);
        input.checked = selected;
    });
}

/**
 * Wire up the UI theme picker on the account page. Listens for 'change' on
 * the radios so mouse, touch and arrow keys all select a theme.
 */
function initUiThemeSelector() {
    document.querySelectorAll('.ui-theme-option input[type="radio"]').forEach(function(input) {
        input.addEventListener('change', function() {
            setUiTheme(input.value);
        });
    });
    updateUiThemeSelector(getUiTheme());
}

// ========================================
// Tile Style (Filled vs Lite)
// ========================================

/**
 * Get the current tile style from DOM attribute (set by server or localStorage fallback)
 */
function getTileStyle() {
    return document.documentElement.getAttribute('data-tile-style') || 'filled';
}

/**
 * Set the tile style and persist to server (falls back to localStorage for unauthenticated users)
 */
function setTileStyle(style) {
    document.documentElement.setAttribute('data-tile-style', style);

    // Update style selector UI if present
    updateStyleSelector(style);
    // Apply lite class to existing tiles
    applyTileStyle(style);
    // Update live preview
    updateLivePreview();

    // Save to server (falls back to localStorage on failure/401)
    saveThemePreference('tile_style', style);
}

/**
 * Update style selector UI to show selected state
 */
function updateStyleSelector(style) {
    const styleOptions = document.querySelectorAll('.style-option');
    styleOptions.forEach(function(option) {
        const input = option.querySelector('input[type="radio"]');
        if (input && input.value === style) {
            option.classList.add('selected');
            input.checked = true;
        } else {
            option.classList.remove('selected');
            if (input) input.checked = false;
        }
    });
}

/**
 * Apply tile style to all material tiles and chips
 */
function applyTileStyle(style) {
    const isLite = style === 'lite';

    // Material tiles
    document.querySelectorAll('.mat-tile').forEach(function(tile) {
        if (isLite) {
            tile.classList.add('lite');
        } else {
            tile.classList.remove('lite');
        }
    });

    // Quick add chips
    document.querySelectorAll('.chip[class*="chip-"]').forEach(function(chip) {
        // Only apply to category-colored chips, not .chip-more etc
        if (chip.className.match(/chip-(agricultural|consumables|fuels|liquids|plastics|ship|alloys|chemicals|construction|drones|electronic|elements|energy|gases|metals|minerals|ores|software|textiles|unit|default)/)) {
            if (isLite) {
                chip.classList.add('lite');
            } else {
                chip.classList.remove('lite');
            }
        }
    });
}

/**
 * Update live preview tiles
 */
function updateLivePreview() {
    const previewContainer = document.querySelector('.theme-live-preview-tiles');
    if (!previewContainer) return;

    const currentStyle = getTileStyle();
    const isLite = currentStyle === 'lite';

    previewContainer.querySelectorAll('.mat-tile').forEach(function(tile) {
        if (isLite) {
            tile.classList.add('lite');
        } else {
            tile.classList.remove('lite');
        }
    });
}

/**
 * Initialize style selector on page load. Listens for 'change' on the radios
 * so mouse, touch and arrow keys all select a style.
 */
function initStyleSelector() {
    const styleInputs = document.querySelectorAll('.style-option input[type="radio"]');
    if (styleInputs.length === 0) return;

    styleInputs.forEach(function(input) {
        input.addEventListener('change', function() {
            setTileStyle(input.value);
        });
    });

    // Initialize UI with current style
    const currentStyle = getTileStyle();
    updateStyleSelector(currentStyle);
}

// localStorage key for each appearance preference, used while logged out
var THEME_STORAGE_KEYS = {
    color_palette: 'pru-theme',
    tile_style: 'pru-tile-style',
    ui_theme: 'pru-ui-theme'
};

/**
 * Save a theme preference to the server via AJAX POST
 * Falls back to localStorage on 401 (unauthenticated) or network error
 */
function saveThemePreference(field, value) {
    var csrfToken = document.querySelector('meta[name="csrf-token"]');
    var token = csrfToken ? csrfToken.getAttribute('content') : '';

    var formData = new FormData();
    formData.append(field, value);
    formData.append('csrf_token', token);

    fetch('/auth/update-theme', {
        method: 'POST',
        body: formData,
        credentials: 'same-origin'
    }).then(function(response) {
        if (response.status === 401) {
            // Not authenticated - save to localStorage as fallback
            localStorage.setItem(THEME_STORAGE_KEYS[field], value);
        } else if (!response.ok) {
            console.warn('Failed to save theme preference:', response.statusText);
        }
    }).catch(function(err) {
        // Network error - save to localStorage as fallback
        localStorage.setItem(THEME_STORAGE_KEYS[field], value);
        console.warn('Network error saving theme, using localStorage fallback:', err);
    });
}

/**
 * Migrate localStorage theme preferences to server (one-time on page load)
 * Runs once when a user has localStorage values but server doesn't have them yet
 */
function migrateLocalStorageTheme() {
    var localTheme = localStorage.getItem('pru-theme');
    var localStyle = localStorage.getItem('pru-tile-style');
    var localUiTheme = localStorage.getItem('pru-ui-theme');

    // Only migrate if we have localStorage values
    if (!localTheme && !localStyle && !localUiTheme) {
        return;
    }

    var csrfToken = document.querySelector('meta[name="csrf-token"]');
    var token = csrfToken ? csrfToken.getAttribute('content') : '';

    var formData = new FormData();
    if (localTheme) {
        formData.append('color_palette', localTheme);
    }
    if (localStyle) {
        formData.append('tile_style', localStyle);
    }
    if (localUiTheme) {
        formData.append('ui_theme', localUiTheme);
    }
    formData.append('csrf_token', token);

    fetch('/auth/update-theme', {
        method: 'POST',
        body: formData,
        credentials: 'same-origin'
    }).then(function(response) {
        if (response.ok) {
            // Successfully migrated - clear localStorage
            localStorage.removeItem('pru-theme');
            localStorage.removeItem('pru-tile-style');
            localStorage.removeItem('pru-ui-theme');
        }
        // 401 = not authenticated, silent no-op (correct behavior)
        // Other errors = retry next page load
    }).catch(function(err) {
        // Network error - retry next page load
        console.warn('Failed to migrate theme preferences:', err);
    });
}

/**
 * Initialize both theme and style on page load
 */
function initThemeAndStyle() {
    // Theme and tile style are already applied by inline script in base.html
    // Just apply the tile style classes to elements
    var currentStyle = getTileStyle();
    applyTileStyle(currentStyle);

    // Initialize selectors if on settings page
    initThemeSelector();
    initUiThemeSelector();
    initStyleSelector();

    // Update live preview if present
    updateLivePreview();

    // Attempt to migrate localStorage preferences to server
    migrateLocalStorageTheme();
}

// Initialize theme and style when DOM is ready
document.addEventListener('DOMContentLoaded', initThemeAndStyle);
