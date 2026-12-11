package com.kinora.tv.core.model

import kotlinx.serialization.Serializable

/** Body of POST /requests. */
@Serializable
data class MediaRequestCreate(
    val mediaType: String,
    val externalId: Long,
    val title: String,
    val posterPath: String? = null,
    val year: Int? = null,
    val overview: String? = null,
    val autoSearch: Boolean = true,
)

@Serializable
data class MediaRequest(
    val id: Long,
    val userId: Long,
    val username: String,
    val mediaType: String,
    val externalId: Long,
    val title: String,
    val posterPath: String? = null,
    val year: Int? = null,
    val overview: String? = null,
    // pending, approved, denied or cancelled.
    val status: String,
    val requestNotes: String? = null,
    val requestedAt: String,
    val reviewedAt: String? = null,
    val reviewedBy: Long? = null,
    val reviewerUsername: String? = null,
    val reviewNotes: String? = null,
    val createdMediaId: Long? = null,
)
