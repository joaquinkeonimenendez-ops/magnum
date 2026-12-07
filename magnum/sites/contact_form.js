// Injected into every built site. Posts the contact form to the Magnum server;
// on static hosting, where that endpoint does not exist, it asks the visitor to call.
(function () {
    var config = document.currentScript.dataset;
    var forms = document.querySelectorAll('#contactForm, form[data-contact-form]');

    function show(form, text, ok) {
        var status = form.querySelector('[data-form-status]') || document.getElementById('formStatus');
        if (!status) return;
        status.textContent = text;
        status.className = 'form-status ' + (ok ? 'success' : 'error');
        status.style.display = 'block';
    }

    function callUs() {
        return config.phone
            ? 'We could not send your message. Please call us at ' + config.phone + '.'
            : 'We could not send your message. Please call us.';
    }

    forms.forEach(function (form) {
        form.addEventListener('submit', function (event) {
            event.preventDefault();
            var data = { slug: config.slug };
            new FormData(form).forEach(function (value, key) {
                data[key] = String(value).trim();
            });
            if (!data.name || !data.email || !data.message) {
                show(form, 'Please fill in your name, email and message.', false);
                return;
            }

            var button = form.querySelector('[type="submit"]');
            if (button) button.disabled = true;
            fetch('/api/contact', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(data)
            })
                .then(function (response) {
                    if (!response.ok) throw new Error('contact endpoint answered ' + response.status);
                    show(form, 'Thank you! Your message was sent. We will get back to you shortly.', true);
                    form.reset();
                })
                .catch(function () {
                    show(form, callUs(), false);
                })
                .finally(function () {
                    if (button) button.disabled = false;
                });
        });
    });
})();
