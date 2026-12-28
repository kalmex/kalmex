-- kalmex:contract The only change to an existing row: the list of models a chat accepts grows by four and loses none, so every model the previous release offers stays allowed. That release does not know the four and never names them.
-- The newest models of services/ai/models.json can be chosen for a chat: Claude Opus 5.6, Claude Sonnet 5.6, GPT 6.2 Astra
-- and Gemini Helium. kalmex_private.front_settings.models is every model that can answer a chat by rule
-- (services/ai/catalog.chat_models; a test compares the two). Nothing chooses a model because it is in this list.

update kalmex_private.front_settings set models = array['claude-opus-5-5', 'claude-sonnet-5-5', 'claude-haiku-5-5', 'claude-fable-5-1', 'claude-fable-5-2', 'claude-opus-4-5', 'gpt-6-astra', 'gpt-6.1-sol', 'gpt-6-luna', 'gemini-3.8-flash', 'gemini-3.5-flash-lite', 'gpt-6.3-astra', 'gpt-6.2-sol', 'gpt-6.1-terra', 'gemini-4-hydrogen', 'gemini-4-carbon', 'gemini-4-neon', 'claude-opus-5-6', 'claude-sonnet-5-6', 'gpt-6.2-astra', 'gemini-helium'] where id;
