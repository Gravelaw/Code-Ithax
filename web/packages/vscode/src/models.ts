import * as vscode from "vscode";

export type Prompt = { system: string; user: string };
/** What a model answered and its name; or why there is no answer, in words (none when the person stopped). */
export type Answer = { text: string; model: string } | { problem?: string };

/** The editor's own chat models (VS Code's Language Model API, ADR-97): a Copilot plan's, and those other
 * extensions add. The one picked last comes first. */
async function pickModel(last: string | undefined): Promise<vscode.LanguageModelChat | undefined | "none"> {
  const models = await vscode.lm.selectChatModels();
  if (models.length === 0) return "none";
  if (models.length === 1) return models[0];
  const sorted = [...models].sort((a, b) => Number(b.id === last) - Number(a.id === last));
  const picked = await vscode.window.showQuickPick(
    sorted.map((model) => ({ label: model.name, description: model.vendor, model })),
    { placeHolder: "Which model? It gets the code named in the next step, on your plan with its provider." },
  );
  return picked?.model;
}

/** Asks one of the editor's models, only from something the person did: VS Code itself asks for consent the
 * first time. The prompt is made once a model is picked, so nothing is read for a request nobody sends. */
export async function askModel(
  title: string,
  memory: vscode.Memento,
  prompt: () => Promise<Prompt | null>,
): Promise<Answer> {
  const model = await pickModel(memory.get<string>("codeithax.model"));
  if (model === "none")
    return { problem: "VS Code has no AI model to use. Sign in to GitHub Copilot in VS Code, then try again." };
  if (!model) return {};
  void memory.update("codeithax.model", model.id);
  const asked = await prompt();
  if (!asked) return {}; // ask() has said why
  return vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: `Code-Ithax: ${title} with ${model.name}`,
      cancellable: true,
    },
    async (_progress, token): Promise<Answer> => {
      try {
        // The API has no system role: the instructions go first, in the same message.
        const message = vscode.LanguageModelChatMessage.User(`${asked.system}\n\n${asked.user}`);
        if ((await model.countTokens(message, token)) > model.maxInputTokens)
          return { problem: `This is too long for ${model.name}. Pick a model that takes more text.` };
        const response = await model.sendRequest([message], { justification: `${title}, as you asked.` }, token);
        let text = "";
        for await (const part of response.text) text += part;
        // A stopped request may end early without an error: half an answer is not kept.
        return token.isCancellationRequested ? {} : { text, model: model.name };
      } catch (e) {
        if (token.isCancellationRequested) return {};
        return { problem: why(e, model.name) };
      }
    },
  );
}

function why(e: unknown, model: string): string {
  if (e instanceof vscode.LanguageModelError) {
    if (e.code === "NoPermissions")
      return `VS Code was not allowed to use ${model} for Code-Ithax, so nothing was sent.`;
    if (e.code === "NotFound") return `${model} is no longer available. Try again with another model.`;
    if (e.code === "Blocked") return `${model} refused the request. Your plan's limit may be used up. ${e.message}`;
  }
  return `${model} did not answer. ${e instanceof Error ? e.message : String(e)}`;
}
