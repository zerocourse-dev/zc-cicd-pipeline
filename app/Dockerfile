# A minimal image so the pipeline's `docker build` step has a target.
FROM ruby:3.3-slim
WORKDIR /app
COPY Gemfile ./
RUN gem install bundler && bundle install
COPY . .
EXPOSE 9292
CMD ["bundle", "exec", "puma", "-p", "9292"]
