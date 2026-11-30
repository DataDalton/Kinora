"use client";
import NamingPreview from "../shared/NamingPreview";
import AutoSizeTextarea from "../shared/AutoSizeTextarea";
import SizeLimitFields from "../shared/SizeLimitFields";

import { useState } from "react";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { X } from "lucide-react";
import { MediaProfileFormData, MoviesTab } from "../types";
import { type NamingPreset, useProfileOptions } from "../profileOptions";
import { useIndexerOptions } from "../useIndexerOptions";
import QualityCheckboxList from "../shared/QualityCheckboxList";

interface MoviesGroupProps {
	formData: MediaProfileFormData;
	setFormData: (data: MediaProfileFormData) => void;
	activeTab: MoviesTab;
}

export default function MoviesGroup({
	formData,
	setFormData,
	activeTab,
}: MoviesGroupProps) {
	const { options } = useProfileOptions();
	const movieIndexerOptions = useIndexerOptions("movie");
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
				movie_folder_format: formData.movie_folder_format + token,
			});
		} else {
			setFormData({
				...formData,
				movie_naming_format: formData.movie_naming_format + token,
			});
		}
	};

	const applyPreset = (preset: NamingPreset) => {
		setFormData({
			...formData,
			movie_folder_format: preset.folder,
			movie_naming_format: preset.file,
		});
	};

	return (
		<div className="space-y-6">
			{activeTab === "indexers" && (
				<div className="space-y-6">
					<div className="bg-blue-500/20 border border-blue-500/30 rounded-lg p-4 mb-4">
						<h4 className="font-semibold text-sm mb-2">
							Movie Indexer Selection
						</h4>
						<p className="text-xs text-muted-foreground">
							Select which indexers to use for movie searches.
							Indexers are searched in priority order.
						</p>
					</div>

					<div>
						<label className="block text-sm font-semibold mb-2">
							Movie Indexers
						</label>
						<p className="text-xs text-muted-foreground mb-2">
							Indexers for movie searches
						</p>
						<div className="flex flex-wrap gap-2 p-3 bg-muted/50 rounded-lg border border-border">
							{movieIndexerOptions.map((indexer) => {
								const index =
									formData.movie_indexers.indexOf(indexer);
								const isSelected = index !== -1;
								return (
									<button
										key={indexer}
										type="button"
										onClick={() => {
											if (isSelected) {
												setFormData({
													...formData,
													movie_indexers:
														formData.movie_indexers.filter(
															(i) =>
																i !== indexer,
														),
												});
											} else {
												setFormData({
													...formData,
													movie_indexers: [
														...formData.movie_indexers,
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
			)}

			{activeTab === "quality" && (
				<div className="space-y-6">
					<div className="bg-blue-500/20 border border-blue-500/30 rounded-lg p-4 mb-4">
						<h4 className="font-semibold text-sm mb-2">
							Movie Quality Settings
						</h4>
						<p className="text-xs text-muted-foreground">
							Configure quality preferences specifically for
							movies. Select all acceptable options.
						</p>
					</div>

					{/* Resolutions */}
					<QualityCheckboxList
						items={options.resolutions}
						selected={formData.movie_resolutions}
						onChange={(items) =>
							setFormData({
								...formData,
								movie_resolutions: items,
							})
						}
						label="Resolutions"
						description="Select all acceptable resolutions for movies"
					/>

					{/* Video Codecs */}
					<QualityCheckboxList
						items={options.codecs}
						selected={formData.movie_codecs}
						onChange={(items) =>
							setFormData({ ...formData, movie_codecs: items })
						}
						label="Video Codecs"
						description="Select all acceptable video codecs for movies"
					/>

					{/* Sources */}
					<QualityCheckboxList
						items={options.sources}
						selected={formData.movie_sources}
						onChange={(items) =>
							setFormData({ ...formData, movie_sources: items })
						}
						label="Sources"
						description="Select all acceptable source types for movies"
					/>

					{/* Audio Codecs */}
					<QualityCheckboxList
						items={options.audio_codecs}
						selected={formData.movie_audio_codecs}
						onChange={(items) =>
							setFormData({
								...formData,
								movie_audio_codecs: items,
							})
						}
						label="Audio Codecs"
						description="Select all acceptable audio codecs for movies"
					/>

					{/* Audio Channels */}
					<QualityCheckboxList
						items={options.audio_channels}
						selected={formData.movie_audio_channels}
						onChange={(items) =>
							setFormData({
								...formData,
								movie_audio_channels: items,
							})
						}
						label="Audio Channels"
						description="Select all acceptable audio channel configurations for movies"
					/>

					{/* HDR Formats */}
					<QualityCheckboxList
						items={options.hdr_formats}
						selected={formData.movie_hdr_formats}
						onChange={(items) =>
							setFormData({
								...formData,
								movie_hdr_formats: items,
							})
						}
						label="HDR Formats"
						description="Select all acceptable HDR formats for movies"
					/>

					{/* Special Editions */}
					<QualityCheckboxList
						items={options.editions}
						selected={formData.movie_editions}
						onChange={(items) =>
							setFormData({ ...formData, movie_editions: items })
						}
						label="Special Editions"
						description="Select all acceptable special editions for movies"
					/>
				</div>
			)}

			{activeTab === "size" && (
				<div className="space-y-6">
					<div className="bg-blue-500/20 border border-blue-500/30 rounded-lg p-4">
						<h4 className="font-semibold text-sm mb-2">
							Movie Size Limits
						</h4>
						<p className="text-xs text-muted-foreground">
							Releases outside these limits are skipped. A limit
							left at zero is not applied.
						</p>
					</div>

					<SizeLimitFields
						minSize={formData.movie_min_size}
						maxSize={formData.movie_max_size}
						onChange={(minSize, maxSize) =>
							setFormData({
								...formData,
								movie_min_size: minSize,
								movie_max_size: maxSize,
							})
						}
						itemLabel="movie"
					/>
				</div>
			)}

			{activeTab === "naming" && (
				<div className="space-y-4">
					<div className="bg-blue-500/20 border border-blue-500/30 rounded-lg p-4 mb-4">
						<h4 className="font-semibold text-sm mb-2">
							Movie Naming Configuration
						</h4>
						<p className="text-xs text-muted-foreground">
							Configure how movie files and folders are named
							using tokens and presets.
						</p>
					</div>

					{/* Movie Folder Format */}
					<div>
						<div className="flex justify-between items-center mb-2">
							<label className="block text-sm font-semibold">
								Movie Folder Format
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
							value={formData.movie_folder_format}
							onChange={(e) =>
								setFormData({
									...formData,
									movie_folder_format: e.target.value,
								})
							}
							className="w-full px-4 py-2.5 border-input bg-background text-foreground border rounded-lg focus:ring-2 focus:ring-primary font-mono text-xs"
						/>
						<NamingPreview
							mediaType="movie"
							folderFormat={formData.movie_folder_format}
							namingFormat={formData.movie_naming_format}
						/>
					</div>

					{/* Movie File Naming Format */}
					<div>
						<div className="flex justify-between items-center mb-2">
							<label className="block text-sm font-semibold">
								Movie File Naming Format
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
						<AutoSizeTextarea
							value={formData.movie_naming_format}
							onChange={(e) =>
								setFormData({
									...formData,
									movie_naming_format: e.target.value,
								})
							}
							className="w-full px-4 py-2.5 border-input bg-background text-foreground border rounded-lg focus:ring-2 focus:ring-primary font-mono text-xs"
							rows={2}
						/>
						<NamingPreview
							mediaType="movie"
							folderFormat={formData.movie_folder_format}
							namingFormat={formData.movie_naming_format}
						/>
					</div>

					{/* Naming Builder Modal */}
					{showBuilder && (
						<div
							className="fixed inset-0 bg-black/50 flex items-center justify-center z-50"
							{...builderBackdropProps}
						>
							<div className="bg-card border border-border rounded-xl shadow-2xl w-full max-w-4xl max-h-[90vh] overflow-hidden">
								<div className="p-4 border-b border-border flex justify-between items-center">
									<h3 className="font-semibold text-lg">
										Movie{" "}
										{activeField === "folder"
											? "Folder"
											: "File"}{" "}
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
									{/* Presets */}
									<div className="mb-6">
										<h4 className="font-semibold text-sm mb-2">
											Quick Presets
										</h4>
										<div className="flex flex-wrap gap-2">
											{options.naming_presets.movie.map(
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

									{/* Current Format */}
									<div className="mb-6">
										<h4 className="font-semibold text-sm mb-2">
											Current Format
										</h4>
										<AutoSizeTextarea
											value={
												activeField === "folder"
													? formData.movie_folder_format
													: formData.movie_naming_format
											}
											onChange={(e) => {
												if (activeField === "folder") {
													setFormData({
														...formData,
														movie_folder_format:
															e.target.value,
													});
												} else {
													setFormData({
														...formData,
														movie_naming_format:
															e.target.value,
													});
												}
											}}
											className="w-full px-4 py-2.5 border-input bg-background text-foreground border rounded-lg focus:ring-2 focus:ring-primary font-mono text-xs"
											rows={3}
										/>
									</div>

									{/* Available Tokens */}
									<div>
										<h4 className="font-semibold text-sm mb-2">
											Available Tokens
										</h4>
										<div className="grid grid-cols-1 md:grid-cols-2 gap-2">
											{options.naming_tokens.movie.map(
												(item) => (
													<button
														key={item.token}
														type="button"
														onClick={() =>
															insertToken(
																item.token,
															)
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
												),
											)}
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
			)}
		</div>
	);
}
