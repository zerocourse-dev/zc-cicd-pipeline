# frozen_string_literal: true

require "sinatra/base"

# Minimal web app with a health endpoint the pipeline can smoke-test.
class App < Sinatra::Base
  get "/up" do
    content_type :json
    '{"status":"ok"}'
  end
end
