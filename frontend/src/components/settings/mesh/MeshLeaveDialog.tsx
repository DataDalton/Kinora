"use client";

import { useState } from "react";
import { AlertTriangle } from "lucide-react";
import { useModalDismiss } from "@/hooks/useModalDismiss";

// The leave confirmation, with the choice to ask members to forget this instance's records.
// It uses the same layout as ConfirmModal, which takes no extra content.
export default function MeshLeaveDialog({
	isOpen,
	meshName,
	pending,
	canForget,
	stopsMesh = false,
	onConfirm,
	onCancel,
}: {
	isOpen: boolean;
	meshName: string;
	pending: boolean;
	canForget: boolean;
	// True for the last mesh while the global mesh is off, which stops the mesh.
	stopsMesh?: boolean;
	onConfirm: (forget: boolean) => void;
	onCancel: () => void;
}) {
	const [forget, setForget] = useState(false);
	const backdropProps = useModalDismiss({
		onClose: onCancel,
		isOpen,
		closeOnOutsideClick: true,
	});

	if (!isOpen) return null;

	return (
		<div
			className="fixed inset-0 backdrop-blur-sm bg-background/50 z-[60] flex items-center justify-center p-4"
			{...backdropProps}
		>
			<div className="bg-background rounded-lg max-w-md w-full border border-border shadow-2xl p-6">
				<div className="flex items-start gap-4 mb-4">
					<div className="p-2 rounded-full bg-destructive/20">
						<AlertTriangle className="w-6 h-6 text-destructive" />
					</div>
					<div className="flex-1">
						<h2 className="text-xl font-bold mb-2">
							{pending ? "Cancel joining" : "Leave mesh"}
						</h2>
						<p className="text-muted-foreground">
							Leave {meshName}? This instance forgets the mesh and
							stops sharing with it. Joining again needs a new
							invite.
						</p>
						{stopsMesh && (
							<p className="text-sm text-muted-foreground mt-2">
								It is the last mesh and the global mesh is off,
								so the mesh stops.
							</p>
						)}
					</div>
				</div>
				{canForget && (
					<label className="flex items-start gap-2 text-sm cursor-pointer">
						<input
							type="checkbox"
							checked={forget}
							onChange={(e) => setForget(e.target.checked)}
							className="mt-1 cursor-pointer"
						/>
						<span>
							<span className="block font-medium">
								Ask members to forget this instance&apos;s
								records
							</span>
							<span className="block text-xs text-muted-foreground mt-0.5">
								Members that honor it delete what this instance
								shared, apart from the membership records the
								mesh needs. Any member may still keep a copy.
							</span>
						</span>
					</label>
				)}
				<div className="flex gap-3 justify-end pt-4">
					<button
						onClick={onCancel}
						className="px-6 py-2 bg-muted text-foreground rounded-lg hover:opacity-90 cursor-pointer transition"
					>
						Cancel
					</button>
					<button
						onClick={() => onConfirm(canForget && forget)}
						className="px-6 py-2 rounded-lg hover:opacity-90 cursor-pointer transition bg-destructive text-destructive-foreground"
					>
						Leave
					</button>
				</div>
			</div>
		</div>
	);
}
