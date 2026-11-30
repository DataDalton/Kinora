"use client";

import { useState, type DragEvent } from "react";
import { Check, Upload } from "lucide-react";
import { formatBytes } from "@/lib/format";

interface FilePickerProps {
	// File types the browse dialog offers, in the input's accept format.
	accept: string;
	// Name and size of the chosen file, or null before one is chosen.
	file: { name: string; size: number } | null;
	// Prompt shown before a file is chosen.
	placeholder: string;
	onFile: (file: File) => void;
}

/**
 * A dashed drop zone that opens the browse dialog on click and takes a file dropped onto it.
 * Shows the chosen file's name and size once one is picked.
 */
export default function FilePicker({
	accept,
	file,
	placeholder,
	onFile,
}: FilePickerProps) {
	const [dragging, setDragging] = useState(false);

	const onDrop = (event: DragEvent<HTMLLabelElement>) => {
		event.preventDefault();
		setDragging(false);
		const dropped = event.dataTransfer.files?.[0];
		if (dropped) onFile(dropped);
	};

	return (
		<label
			onDragOver={(event) => {
				event.preventDefault();
				setDragging(true);
			}}
			onDragLeave={() => setDragging(false)}
			onDrop={onDrop}
			className={`flex items-center justify-between gap-3 p-4 rounded-lg border border-dashed transition cursor-pointer ${
				dragging
					? "border-primary bg-primary/10"
					: "border-border hover:border-primary/50 hover:bg-muted/30"
			}`}
		>
			<span className="flex items-center gap-3 min-w-0">
				<Upload className="w-5 h-5 text-muted-foreground shrink-0" />
				<span className="min-w-0">
					<span className="block text-sm font-medium truncate">
						{file ? file.name : placeholder}
					</span>
					<span className="block text-xs text-muted-foreground mt-0.5">
						{file
							? formatBytes(file.size)
							: "Click to browse or drop a file here"}
					</span>
				</span>
			</span>
			{file && <Check className="w-4 h-4 text-green-500 shrink-0" />}
			<input
				type="file"
				className="hidden"
				accept={accept}
				onChange={(event) => {
					const chosen = event.target.files?.[0];
					if (chosen) onFile(chosen);
					// Clears the input so choosing the same file again still reports it.
					event.target.value = "";
				}}
			/>
		</label>
	);
}
