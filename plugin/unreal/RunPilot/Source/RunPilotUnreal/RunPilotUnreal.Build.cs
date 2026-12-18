using UnrealBuildTool;

public class RunPilotUnreal : ModuleRules
{
	public RunPilotUnreal(ReadOnlyTargetRules Target) : base(Target)
	{
		PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;

		PrivateDependencyModuleNames.AddRange(new string[]
		{
			"Core", "CoreUObject", "Engine", "InputCore", "Json", "JsonUtilities", "HTTPServer", "ImageWrapper"
		});

		// The connector exists only in builds a developer runs: a Shipping build carries none of it.
		bool bEnabled = Target.Configuration != UnrealTargetConfiguration.Shipping
			&& Target.Platform == UnrealTargetPlatform.Win64;
		PrivateDefinitions.Add("RUNPILOT_ENABLED=" + (bEnabled ? "1" : "0"));
	}
}
