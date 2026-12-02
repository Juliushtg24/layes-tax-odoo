# Odoo 20 + SDK Anthropic / OpenAI untuk asisten AI di l10n_id_layes_consultant (controllers/api_ai.py).
# Tanpa paket ini modul tetap jalan; endpoint AI menjawab 503 dan frontend menyembunyikan tombol AI.
FROM odoo:20
USER root
# Beberapa dependency (typing_extensions, idna) sudah dipasang Debian dan tidak bisa di-uninstall pip. --ignore-installed
# memasang versi baru di /usr/local (didahulukan Python, kompatibel ke belakang) tanpa menyentuh paket Debian.
RUN pip install --no-cache-dir --break-system-packages --ignore-installed "anthropic>=1,<2" "openai>=2,<3"
USER odoo
