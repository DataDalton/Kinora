// Runs work, then cleanup whether work finished or failed. React Compiler skips a component
// that holds a finally block, so components keep theirs here.
export async function withCleanup<T>(
	work: () => Promise<T>,
	cleanup: () => void,
): Promise<T> {
	try {
		return await work();
	} finally {
		cleanup();
	}
}
