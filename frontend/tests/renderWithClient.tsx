import type { ReactElement } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";

// Renders inside a fresh query client with retries off, so a failed query settles at once
// and no cache is shared between tests.
export function renderWithClient(ui: ReactElement) {
	const queryClient = new QueryClient({
		defaultOptions: {
			queries: { retry: false, gcTime: Infinity },
			mutations: { retry: false },
		},
	});
	return {
		queryClient,
		...render(
			<QueryClientProvider client={queryClient}>
				{ui}
			</QueryClientProvider>,
		),
	};
}
