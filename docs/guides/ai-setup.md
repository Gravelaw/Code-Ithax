# Set up AI features

Code-Ithax can ask a language model to write a README summary, explain an error, or suggest where an
unclear call goes. It is off until you set it up, and it asks only when you press the button. Pick one way:

| You have | Run in a terminal | Who bills you |
| --- | --- | --- |
| A ChatGPT plan | `codeithax llm login` | Your plan, within its limits |
| A Claude plan | Connect Claude Code to Code-Ithax ([how](mcp-setup.md)) | Your plan, within its limits |
| An API key from Anthropic or OpenAI | See [API key](#api-key) | The provider, for what you use |
| A model on your computer | See [Local model](#local-model) | Nobody |

Reload the page in Code-Ithax afterwards. `codeithax llm show` tells what is set up.

## ChatGPT plan

```bash
codeithax llm login
```

Your browser opens OpenAI's page. Sign in there and allow Code-Ithax to use your plan. The terminal then says
which model it uses.

- Choose another model: `codeithax llm models` lists them, then
  `codeithax llm set --route subscription --model NAME`.
- See or limit what Code-Ithax uses: [ChatGPT's usage settings](https://chatgpt.com/settings/usage).
- Sign out: `codeithax llm logout`. Use another account: `codeithax llm login --new-account`.

OpenAI decides which plans and workspaces may do this, and offers it as a preview, so it may change.

## Claude plan

Anthropic does not let other apps use a Claude plan directly, so Code-Ithax has no Claude sign-in. Your own
Claude Code can do the work instead. [Connect it to Code-Ithax](mcp-setup.md), then ask it, for example:

> Write a summary of the `app/geo` folder with Code-Ithax and save it as a draft.

The draft appears on the Summaries screen for you to review. To press the buttons in Code-Ithax itself, use
an API key.

## API key

```bash
codeithax llm set --route api_key --provider anthropic --model MODEL_NAME
codeithax llm key --provider anthropic
```

The second command asks for the key and keeps it in your operating system's keychain. Use `openai` for OpenAI.

## Local model

For Ollama, LM Studio or any OpenAI-compatible server on this computer:

```bash
codeithax llm set --route local --base-url http://127.0.0.1:11434/v1 --model MODEL_NAME
```

## Privacy

- **What is sent, and when.** Only when you ask for a summary, an explanation or call suggestions, and only from
  a folder you trust: the facts and code the button's text names, with secrets removed. It goes to the one
  provider you set up, whose own privacy policy applies. Nothing goes to Code-Ithax's authors.
- **What is kept.** The answer, on this computer. With a ChatGPT sign-in also your email address, an account ID, a
  random ID for this computer and the sign-in's tokens, in `~/.codeithax/chatgpt.json`, which only your user
  account can read.
- **How to remove it.** `codeithax llm logout` ends the sign-in here and at OpenAI. Delete the file to remove the
  rest, and disconnect Code-Ithax in ChatGPT's settings.
