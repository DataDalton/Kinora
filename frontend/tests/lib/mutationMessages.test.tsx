import {
	QueryClient,
	QueryClientProvider,
	useMutation,
	type UseMutationOptions,
} from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import {
	connectMutationMessages,
	createMutationCache,
} from "@/lib/mutationMessages";

const error = vi.fn();
const success = vi.fn();
let disconnect: () => void;

beforeEach(() => {
	error.mockClear();
	success.mockClear();
	disconnect = connectMutationMessages({ error, success });
});
afterEach(() => disconnect());

function Change(options: UseMutationOptions) {
	const change = useMutation(options);
	return <button onClick={() => change.mutate()}>Go</button>;
}

async function run(options: UseMutationOptions) {
	const client = new QueryClient({
		mutationCache: createMutationCache(),
		defaultOptions: { mutations: { retry: false } },
	});
	render(
		<QueryClientProvider client={client}>
			<Change {...options} />
		</QueryClientProvider>,
	);
	await act(async () => screen.getByText("Go").click());
}

const failure = (status: number, detail?: string) => async () => {
	throw { response: { status, data: { detail } } };
};

describe("messages of changes", () => {
	test("a failure nothing else reports shows one message with the reason", async () => {
		await run({
			mutationFn: failure(500, "The disk is full"),
			meta: { errorTitle: "Couldn't save the setting" },
		});
		expect(error).toHaveBeenCalledTimes(1);
		expect(error).toHaveBeenCalledWith(
			"Couldn't save the setting",
			"The disk is full",
		);
	});

	test("a failure without a title still shows one", async () => {
		await run({ mutationFn: failure(500) });
		expect(error).toHaveBeenCalledTimes(1);
	});

	test("a change with its own error handler adds no second message", async () => {
		const onError = vi.fn();
		await run({ mutationFn: failure(500), onError });
		expect(onError).toHaveBeenCalledTimes(1);
		expect(error).not.toHaveBeenCalled();
	});

	test("a change that shows its error in place adds no message", async () => {
		await run({
			mutationFn: failure(500),
			meta: { inlineError: true },
		});
		expect(error).not.toHaveBeenCalled();
	});

	test("an ended session is left to the sign-in page", async () => {
		await run({ mutationFn: failure(401) });
		expect(error).not.toHaveBeenCalled();
	});

	test("a change with nothing to see says that it worked", async () => {
		await run({
			mutationFn: async () => null,
			meta: { successMessage: "Setting saved" },
		});
		expect(success).toHaveBeenCalledWith("Setting saved");
		expect(error).not.toHaveBeenCalled();
	});
});
