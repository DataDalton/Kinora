import { useState } from "react";

// The items ticked on a library list. The selection stays while paging, so items of several
// pages can be ticked together, and leaving selection mode clears it.
export function useBulkSelection() {
	const [isSelectionMode, setIsSelectionMode] = useState(false);
	const [selectedIds, setSelectedIds] = useState<number[]>([]);

	const toggleItem = (id: number) =>
		setSelectedIds((previous) =>
			previous.includes(id)
				? previous.filter((other) => other !== id)
				: [...previous, id],
		);

	const leaveSelection = () => {
		setIsSelectionMode(false);
		setSelectedIds([]);
	};

	const toggleSelectionMode = () => {
		if (isSelectionMode) leaveSelection();
		else setIsSelectionMode(true);
	};

	return {
		isSelectionMode,
		selectedIds,
		setSelectedIds,
		toggleItem,
		toggleSelectionMode,
		leaveSelection,
	};
}
