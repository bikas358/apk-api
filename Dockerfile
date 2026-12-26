FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends openjdk-17-jdk-headless wget unzip && rm -rf /var/lib/apt/lists/*
ENV ANDROID_HOME=/opt/sdk
RUN wget -q https://dl.google.com/android/repository/commandlinetools-linux-15859902_latest.zip -O /tmp/t.zip \
 && mkdir -p /opt/sdk/cmdline-tools && unzip -q /tmp/t.zip -d /opt/sdk/cmdline-tools \
 && mv /opt/sdk/cmdline-tools/cmdline-tools /opt/sdk/cmdline-tools/latest && rm /tmp/t.zip \
 && yes | /opt/sdk/cmdline-tools/latest/bin/sdkmanager --licenses > /dev/null \
 && /opt/sdk/cmdline-tools/latest/bin/sdkmanager "build-tools;35.0.0" "platforms;android-35" > /dev/null
WORKDIR /opt/apk
COPY MainActivity.java app.py ./
RUN javac --release 8 -classpath /opt/sdk/platforms/android-35/android.jar -d classes MainActivity.java \
 && /opt/sdk/build-tools/35.0.0/d8 --release --min-api 23 --lib /opt/sdk/platforms/android-35/android.jar --output . $(find classes -name '*.class') \
 && keytool -genkeypair -keystore key.jks -storepass android -keypass android -alias k -keyalg RSA -keysize 2048 -validity 10000 -dname CN=WebApp
RUN pip install --no-cache-dir flask==3.1.3 gunicorn==23.0.0
ENV JAVA_TOOL_OPTIONS=-Xmx192m
CMD gunicorn -w 1 --threads 4 --timeout 120 -b 0.0.0.0:${PORT:-10000} app:app
