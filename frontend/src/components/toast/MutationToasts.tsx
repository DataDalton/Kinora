"use client";

import { useEffect } from "react";
import { connectMutationMessages } from "@/lib/mutationMessages";
import { useToast } from "./ToastProvider";

// Shows the messages of changes that no component reports itself as pop-ups.
export default function MutationToasts() {
	const toast = useToast();
	useEffect(
		() =>
			connectMutationMessages({
				error: (title, description) =>
					toast.error(title, { description }),
				success: (title) => toast.success(title),
			}),
		[toast],
	);
	return null;
}
