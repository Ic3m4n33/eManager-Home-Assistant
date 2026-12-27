# Obraz dodatku eManager. Buduje go GitHub Actions (.github/workflows/image.yml), a Home Assistant pobiera gotowy.
# Obraz bazowy wpisany NA STAŁE: oficjalny Python 3.12 (Debian) – ma pip i gotowe paczki
# numpy/scikit-learn dla ARM64, więc nic się nie kompiluje, a instalacja trwa kilka minut.
# Supervisor podaje swój BUILD_FROM (obraz HA na Alpine, bez Pythona) – celowo go nie używamy.
FROM docker.io/library/python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# 1) biblioteki obliczeniowe (gotowe paczki „wheel” dla aarch64 i amd64) + strefy czasowe
#    numpy < 2.4: od 2.4 gotowe paczki dla x86 wymagają procesora x86-64-v2 (SSE4.2, POPCNT) – starsze komputery
#    i maszyny wirtualne z typem CPU „qemu64/kvm64” kończyły się błędem „NumPy was built with baseline
#    optimizations (X86_V2)…”. Na HA Yellow / Raspberry Pi (aarch64) to bez znaczenia.
RUN pip install "numpy>=1.26,<2.4" "scikit-learn>=1.4,<2" "pyyaml>=6" "tzdata" "setuptools>=68" "wheel"

# 2) sam domplan
COPY app /app
RUN pip install --no-deps --no-build-isolation /app && rm -rf /app

# 3) skrypt startowy dodatku
COPY run.py /run.py
CMD ["python3", "/run.py"]
