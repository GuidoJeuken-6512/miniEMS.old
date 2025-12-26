# https://developers.home-assistant.io/docs/add-ons/configuration#add-on-dockerfile
ARG BUILD_FROM
FROM $BUILD_FROM

# Execute during the build of the image
ARG TEMPIO_VERSION BUILD_ARCH
RUN \
    curl -sSLf -o /usr/bin/tempio \
    "https://github.com/home-assistant/tempio/releases/download/${TEMPIO_VERSION}/tempio_${BUILD_ARCH}"

# Install Python and pip (separate layer for better caching)
RUN \
    apk add --no-cache \
    python3 \
    py3-pip

# Copy requirements first for better caching
COPY requirements.txt /tmp/requirements.txt

# Install Python packages (separate layer for better caching)
# Using --no-cache-dir to reduce image size, but this layer will be cached
RUN \
    pip3 install --no-cache-dir --upgrade pip && \
    pip3 install --no-cache-dir -r /tmp/requirements.txt && \
    rm /tmp/requirements.txt

# Copy root filesystem (this should be last to maximize cache hits)
COPY rootfs /

# Ensure run scripts are executable
RUN chmod +x /etc/services.d/*/run 2>/dev/null || true
RUN chmod +x /usr/bin/*.py 2>/dev/null || true

