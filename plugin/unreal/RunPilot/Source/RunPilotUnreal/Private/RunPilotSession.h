// The lab start: the session RunPilot wrote, its checks, the claim on the run and the way a lab game ends.
#pragma once

#include "CoreMinimal.h"

#if RUNPILOT_ENABLED

#include "Dom/JsonObject.h"

namespace RunPilot
{
	extern const TCHAR* const ConnectorVersion;

	/** What session.json said. The token lives in memory only: the file is rewritten without it. */
	struct FSession
	{
		FString RunId;
		FString RunDir;
		FString PersistDir;
		FString Token;
		FString Game;
		int32 Port = 17630;
		int32 LeaseTtlMs = 5000;
		double OrphanExitMinutes = 10.0;
		uint64 ReturnFocusHwnd = 0;
		int32 WindowWidth = 1280;
		int32 WindowHeight = 720;
	};

	/** The claimed session, or null when RunPilot didn't start this game. */
	const FSession* Active();

	/**
	 * Reads -RunPilotSession=<run folder>\session.json and claims the run. Returns false, and the connector stays inert,
	 * when the argument is absent. When it is present and anything about it is wrong, the process ends at once: a lab
	 * start never plays unguarded.
	 */
	bool Claim();

	/** Writes exit.json into the run folder (flushed to disk) and ends the process at once, before any shutdown code. */
	[[noreturn]] void LabExit(const FString& Reason, int32 Code = 0);

	/** Records that the game is ending on its own (its window closed, or its own code quit), without ending it. */
	void NoteGameExit();

	/** Writes JSON to Path through Path.tmp and a replace, so a reader never sees half a file. */
	bool WriteJsonFile(const FString& Path, const TSharedRef<FJsonObject>& Object);

	/** Appends text to a file in the run folder; the caller ends each line with a newline. */
	void AppendText(const FString& Path, const FString& Text);

	FString ToJson(const TSharedRef<FJsonObject>& Object);
	FString IsoUtcNow();
	FString NormalizedDir(const FString& Path);
}

#endif
