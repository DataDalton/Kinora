"use client";
import NamingPreview from "../shared/NamingPreview";
import AutoSizeTextarea from "../shared/AutoSizeTextarea";
import SizeLimitFields from "../shared/SizeLimitFields";

import { useState } from "react";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { X } from "lucide-react";
import { MediaProfileFormData, TVShowsTab } from "../types";
import {
	type NamingPreset,
	choiceFor,
	choicesFor,
	useProfileOptions,
} from "../profileOptions";
import { QualityCheckboxList } from "../shared";
import { useIndexerOptions } from "../useIndexerOptions";

interface TVShowsGroupProps {
	formData: MediaProfileFormData;
	setFormData: (data: MediaProfileFormData) => void;
	activeTab: TVShowsTab;
}

export default function TVShowsGroup({
	formData,
	setFormData,
	activeTab,
}: TVShowsGroupProps) {
	const { options } = useProfileOptions();
	const showIndexerOptions = useIndexerOptions("show");
	const [showBuilder, setShowBuilder] = useState(false);
	const [activeField, setActiveField] = useState<"folder" | "file">("file");
	const builderBackdropProps = useModalDismiss({
		onClose: () => setShowBuilder(false),
		isOpen: showBuilder,
		closeOnOutsideClick: false,
	});

	const insertToken = (token: string) => {
		if (activeField === "folder") {
			setFormData({
				...formData,
				show_folder_format: formData.show_folder_format + token,
			});
		} else {
			setFormData({
				...formData,
				show_naming_format: formData.show_naming_format + token,
			});
		}
	};

	const applyPreset = (preset: NamingPreset) => {
		setFormData({
			...formData,
			show_folder_format: preset.folder,
			show_naming_format: preset.file,
		});
	};

	const renderIndexersTab = () => (
		<div className="space-y-6">
			<div className="bg-blue-500/20 border border-blue-500/30 rounded-lg p-4 mb-4">
				<h4 className="font-semibold text-sm mb-2">
					TV Show Indexer Configuration
				</h4>
				<p className="text-xs text-muted-foreground">
					Configure indexer priority for TV shows. Higher priority
					indexers are searched first.
				</p>
			</div>

			<div>
				<label className="block text-sm font-semibold mb-2">
					TV Show Indexers
				</label>
				<p className="text-xs text-muted-foreground mb-2">
					Indexers for TV show searches
				</p>
				<div className="flex flex-wrap gap-2 p-3 bg-muted/50 rounded-lg border border-border">
					{showIndexerOptions.map((indexer) => {
						const index = formData.show_indexers.indexOf(indexer);
						const isSelected = index !== -1;
						return (
							<button
								key={indexer}
								type="button"
								onClick={() => {
									if (isSelected) {
										setFormData({
											...formData,
											show_indexers:
												formData.show_indexers.filter(
													(i) => i !== indexer,
												),
										});
									} else {
										setFormData({
											...formData,
											show_indexers: [
												...formData.show_indexers,
												indexer,
											],
										});
									}
								}}
								className={`flex items-center gap-2 px-3 py-1.5 rounded-lg text-sm font-medium transition-all cursor-pointer ${
									isSelected
										? "bg-primary/20 border-2 border-primary"
										: "bg-background border border-border hover:border-primary/50"
								}`}
							>
								{isSelected && (
									<span className="text-xs text-muted-foreground">
										#{index + 1}
									</span>
								)}
								<span>{indexer}</span>
							</button>
						);
					})}
				</div>
			</div>
		</div>
	);

	const renderQualityTab = () => (
		<div className="space-y-6">
			<div className="bg-blue-500/20 border border-blue-500/30 rounded-lg p-4 mb-4">
				<h4 className="font-semibold text-sm mb-2">
					TV Show Quality Settings
				</h4>
				<p className="text-xs text-muted-foreground">
					Configure quality preferences specific to TV shows. These
					settings override global quality settings.
				</p>
			</div>

			<QualityCheckboxList
				items={options.resolutions}
				selected={formData.show_resolutions}
				onChange={(items) =>
					setFormData({ ...formData, show_resolutions: items })
				}
				label="TV Show Resolutions"
				description="Select resolutions for TV shows. Rank #1 is the best quality."
			/>

			<QualityCheckboxList
				items={options.codecs}
				selected={formData.show_codecs}
				onChange={(items) =>
					setFormData({ ...formData, show_codecs: items })
				}
				label="TV Show Video Codecs"
				description="Select video codecs for TV shows."
			/>

			<QualityCheckboxList
				items={options.sources}
				selected={formData.show_sources}
				onChange={(items) =>
					setFormData({ ...formData, show_sources: items })
				}
				label="TV Show Sources"
				description="Select sources for TV shows."
			/>

			<QualityCheckboxList
				items={options.audio_codecs}
				selected={formData.show_audio_codecs}
				onChange={(items) =>
					setFormData({ ...formData, show_audio_codecs: items })
				}
				label="TV Show Audio Codecs"
				description="Select audio codecs for TV shows."
			/>

			<QualityCheckboxList
				items={options.audio_channels}
				selected={formData.show_audio_channels}
				onChange={(items) =>
					setFormData({ ...formData, show_audio_channels: items })
				}
				label="TV Show Audio Channels"
				description="Select audio channel configurations for TV shows."
			/>

			<QualityCheckboxList
				items={options.hdr_formats}
				selected={formData.show_hdr_formats}
				onChange={(items) =>
					setFormData({ ...formData, show_hdr_formats: items })
				}
				label="TV Show HDR Formats"
				description="Select HDR formats for TV shows."
			/>
		</div>
	);

	const renderSizeTab = () => (
		<div className="space-y-6">
			<div className="bg-blue-500/20 border border-blue-500/30 rounded-lg p-4">
				<h4 className="font-semibold text-sm mb-2">
					TV Show Size Limits
				</h4>
				<p className="text-xs text-muted-foreground">
					Releases outside these limits are skipped. Limits are per
					episode, so a season pack or batch is measured by its size
					divided by the episodes it holds. A limit left at zero is
					not applied.
				</p>
			</div>

			<SizeLimitFields
				minSize={formData.show_min_size}
				maxSize={formData.show_max_size}
				onChange={(minSize, maxSize) =>
					setFormData({
						...formData,
						show_min_size: minSize,
						show_max_size: maxSize,
					})
				}
				itemLabel="TV episode"
			/>
		</div>
	);

	const renderNamingTab = () => (
		<div className="space-y-4">
			<div className="bg-blue-500/20 border border-blue-500/30 rounded-lg p-4 mb-4">
				<h4 className="font-semibold text-sm mb-2">
					TV Show Naming Configuration
				</h4>
				<p className="text-xs text-muted-foreground">
					Configure folder structure and file naming format for TV
					shows.
				</p>
			</div>

			<div>
				<div className="flex justify-between items-center mb-2">
					<label className="block text-sm font-semibold">
						Show Folder Format
					</label>
					<button
						type="button"
						onClick={() => {
							setActiveField("folder");
							setShowBuilder(true);
						}}
						className="px-3 py-1 text-xs bg-primary text-primary-foreground rounded hover:opacity-90 cursor-pointer"
					>
						Open Builder
					</button>
				</div>
				<input
					type="text"
					value={formData.show_folder_format}
					onChange={(e) =>
						setFormData({
							...formData,
							show_folder_format: e.target.value,
						})
					}
					className="w-full px-4 py-2.5 border-input bg-background text-foreground border rounded-lg focus:ring-2 focus:ring-primary font-mono text-xs"
				/>
				<NamingPreview
					mediaType="show"
					folderFormat={formData.show_folder_format}
					namingFormat={formData.show_naming_format}
				/>
			</div>

			<div>
				<div className="flex justify-between items-center mb-2">
					<label className="block text-sm font-semibold">
						Show File Naming Format
					</label>
					<button
						type="button"
						onClick={() => {
							setActiveField("file");
							setShowBuilder(true);
						}}
						className="px-3 py-1 text-xs bg-primary text-primary-foreground rounded hover:opacity-90 cursor-pointer"
					>
						Open Builder
					</button>
				</div>
				<input
					type="text"
					value={formData.show_naming_format}
					onChange={(e) =>
						setFormData({
							...formData,
							show_naming_format: e.target.value,
						})
					}
					className="w-full px-4 py-2.5 border-input bg-background text-foreground border rounded-lg focus:ring-2 focus:ring-primary font-mono text-xs"
				/>
				<NamingPreview
					mediaType="show"
					folderFormat={formData.show_folder_format}
					namingFormat={formData.show_naming_format}
				/>
			</div>

			{showBuilder && (
				<div
					className="fixed inset-0 bg-black/50 flex items-center justify-center z-50"
					{...builderBackdropProps}
				>
					<div className="bg-card border border-border rounded-xl shadow-2xl w-full max-w-4xl max-h-[90vh] overflow-hidden">
						<div className="p-4 border-b border-border flex justify-between items-center">
							<h3 className="font-semibold text-lg">
								TV Show{" "}
								{activeField === "folder" ? "Folder" : "File"}{" "}
								Naming Builder
							</h3>
							<button
								type="button"
								onClick={() => setShowBuilder(false)}
								className="text-muted-foreground hover:text-foreground cursor-pointer"
							>
								<X className="w-5 h-5" />
							</button>
						</div>

						<div className="p-4 overflow-y-auto max-h-[calc(90vh-120px)]">
							<div className="mb-6">
								<h4 className="font-semibold text-sm mb-2">
									Quick Presets
								</h4>
								<div className="flex flex-wrap gap-2">
									{options.naming_presets.show.map(
										(preset) => (
											<button
												key={preset.name}
												type="button"
												onClick={() =>
													applyPreset(preset)
												}
												className="px-3 py-1.5 text-xs bg-muted hover:bg-muted/80 rounded-lg cursor-pointer"
											>
												{preset.name}
											</button>
										),
									)}
								</div>
							</div>

							<div className="mb-6">
								<h4 className="font-semibold text-sm mb-2">
									Current Format
								</h4>
								<AutoSizeTextarea
									value={
										activeField === "folder"
											? formData.show_folder_format
											: formData.show_naming_format
									}
									onChange={(e) => {
										if (activeField === "folder") {
											setFormData({
												...formData,
												show_folder_format:
													e.target.value,
											});
										} else {
											setFormData({
												...formData,
												show_naming_format:
													e.target.value,
											});
										}
									}}
									className="w-full px-4 py-2.5 border-input bg-background text-foreground border rounded-lg focus:ring-2 focus:ring-primary font-mono text-xs"
									rows={3}
								/>
							</div>

							<div>
								<h4 className="font-semibold text-sm mb-2">
									Available Tokens
								</h4>
								<div className="grid grid-cols-1 md:grid-cols-2 gap-2">
									{options.naming_tokens.show.map((item) => (
										<button
											key={item.token}
											type="button"
											onClick={() =>
												insertToken(item.token)
											}
											className="flex flex-col items-start p-3 bg-muted/50 hover:bg-muted rounded-lg border border-border cursor-pointer text-left"
										>
											<code className="text-xs font-mono text-primary">
												{item.token}
											</code>
											<span className="text-xs text-muted-foreground mt-1">
												{item.description}
											</span>
											<span className="text-xs text-muted-foreground/70 mt-0.5">
												e.g., {item.example}
											</span>
										</button>
									))}
								</div>
							</div>
						</div>

						<div className="p-4 border-t border-border flex justify-end">
							<button
								type="button"
								onClick={() => setShowBuilder(false)}
								className="px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 cursor-pointer"
							>
								Done
							</button>
						</div>
					</div>
				</div>
			)}
		</div>
	);

	const renderOptionsTab = () => (
		<div className="space-y-6">
			<div className="bg-blue-500/20 border border-blue-500/30 rounded-lg p-4 mb-4">
				<h4 className="font-semibold text-sm mb-2">TV Show Options</h4>
				<p className="text-xs text-muted-foreground">
					Configure TV show specific options like season pack
					preferences.
				</p>
			</div>

			<div>
				<label className="block text-sm font-semibold mb-2">
					Season Pack Preference
				</label>
				<p className="text-xs text-muted-foreground mb-2">
					Choose whether to prioritize season packs or individual
					episodes for TV shows
				</p>
				<div className="grid grid-cols-3 gap-2">
					{choicesFor(options, "season_pack_preference").map(
						(choice) => (
							<button
								key={choice.value}
								type="button"
								onClick={() =>
									setFormData({
										...formData,
										season_pack_preference: choice.value,
									})
								}
								className={`px-4 py-2.5 rounded-lg font-medium transition-all cursor-pointer ${
									formData.season_pack_preference ===
									choice.value
										? "bg-primary text-primary-foreground shadow-md"
										: "bg-muted text-muted-foreground hover:bg-muted/80"
								}`}
							>
								{choice.label}
							</button>
						),
					)}
				</div>
				<p className="text-xs text-muted-foreground mt-2">
					{
						choiceFor(
							options,
							"season_pack_preference",
							formData.season_pack_preference,
						)?.description
					}
				</p>
			</div>
		</div>
	);

	return (
		<div className="space-y-6">
			{activeTab === "indexers" && renderIndexersTab()}
			{activeTab === "quality" && renderQualityTab()}
			{activeTab === "size" && renderSizeTab()}
			{activeTab === "naming" && renderNamingTab()}
			{activeTab === "options" && renderOptionsTab()}
		</div>
	);
}
