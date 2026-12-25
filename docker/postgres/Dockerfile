# PostgreSQL with pgvector, which stores the document passages for search.
#
# Built on the image this project has always used, so an existing data volume keeps
# working. The ready-made pgvector images are based on Debian, which sorts text in
# another order than Alpine: the indexes of an existing volume would be wrong there.
FROM postgres:16-alpine AS build
ADD https://github.com/pgvector/pgvector/archive/refs/tags/v1.0.0.tar.gz /tmp/pgvector.tar.gz
# OPTFLAGS: run on any CPU, not only on the kind that builds the image; and a constant
# that Alpine's C library lacks.
RUN echo "4c51677b5620bce4544f06b34e354805ce05662be58927ae6119ce54c4d15952  /tmp/pgvector.tar.gz" | sha256sum -c - \
    && apk add --no-cache build-base \
    && mkdir /tmp/pgvector && tar -xzf /tmp/pgvector.tar.gz -C /tmp/pgvector --strip-components=1 \
    && cd /tmp/pgvector \
    && make OPTFLAGS="-DFLT16_MAX=__FLT16_MAX__" with_llvm=no && make install DESTDIR=/out with_llvm=no

FROM postgres:16-alpine
COPY --from=build /out/usr/local /usr/local
