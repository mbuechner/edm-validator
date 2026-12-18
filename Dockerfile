FROM maven:3-amazoncorretto-25@sha256:e2d94dc62db4617a16bef9253221b275b4d80666ec631562ead0e6ef9f7f9aed AS build

ARG SOURCE_DATE_EPOCH

WORKDIR /workspace

COPY pom.xml package.json package-lock.json ./
COPY tools ./tools
COPY src ./src

RUN if [ -n "$SOURCE_DATE_EPOCH" ]; then \
        set -- "-Dproject.build.outputTimestamp=$SOURCE_DATE_EPOCH"; \
    fi \
    && mvn -B -ntp -DskipTests verify "$@"

FROM amazoncorretto:25@sha256:84b86f379f8e04caf7b1ddc5326411f5eac161dbcdd2b547de7023902be7f5a5

ENV APP_BASE_PATH=/app/edm-validator \
    JAVA_OPTS=""

WORKDIR /app

COPY --from=build /workspace/target/edm-validator.jar ./
COPY --from=build /workspace/target/classes/META-INF/sbom/application.cdx.json ./edm-validator-sbom.json

USER 10001:10001

# Embedded Tomcat needs a writable temporary directory with --read-only.
VOLUME ["/tmp"]

EXPOSE 8080

ENTRYPOINT ["sh", "-c", "set -f; exec java $JAVA_OPTS -jar /app/edm-validator.jar \"$@\"", "--"]
