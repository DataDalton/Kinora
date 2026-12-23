// The pop-up messages of changes sent to the server. A failed change always shows one, unless
// its component shows the error itself. A change with nothing to see on the page names a
// message for when it worked.
import { MutationCache, type Mutation } from "@tanstack/react-query";
import { apiErrorMessage } from "@/lib/apiError";

declare module "@tanstack/react-query" {
	interface Register {
		mutationMeta: {
			// The component renders the mutation's error in place.
			inlineError?: boolean;
			// Title of the message shown when the mutation fails.
			errorTitle?: string;
			// Message shown when the mutation works.
			successMessage?: string;
		};
	}
}

export interface MutationMessenger {
	error: (title: string, description: string) => void;
	success: (title: string) => void;
}

type AnyMutation = Mutation<unknown, unknown, unknown, unknown>;

const DEFAULT_TITLE = "That didn't work";
const NO_ANSWER = "The server didn't answer. Try again.";

// The query client is created above the pop-up messages, so they connect themselves here.
let messenger: MutationMessenger | null = null;

export function connectMutationMessages(next: MutationMessenger): () => void {
	messenger = next;
	return () => {
		if (messenger === next) messenger = null;
	};
}

function reportError(error: unknown, mutation: AnyMutation): void {
	if (mutation.options.onError || mutation.meta?.inlineError) return;
	// An ended session leads to the sign-in page, which explains itself.
	const status = (error as { response?: { status?: number } })?.response
		?.status;
	if (status === 401) return;
	messenger?.error(
		mutation.meta?.errorTitle ?? DEFAULT_TITLE,
		apiErrorMessage(error, NO_ANSWER),
	);
}

function reportSuccess(mutation: AnyMutation): void {
	const message = mutation.meta?.successMessage;
	if (message) messenger?.success(message);
}

export function createMutationCache(): MutationCache {
	return new MutationCache({
		onError: (error, _variables, _result, mutation) =>
			reportError(error, mutation),
		onSuccess: (_data, _variables, _result, mutation) =>
			reportSuccess(mutation),
	});
}
