using System;
using System.Reflection;
using Unity.InferenceEngine;
using UnityEditor;
using UnityEngine;

/// <summary>
/// Imports <c>policy.onnx</c> through Sentis and checks the 31→2 bind.
///
///   Unity -batchmode -nographics -quit -projectPath unity6.6 -executeMethod OnnxPolicyEditor.Bind -logFile Logs/onnx-bind.log
/// </summary>
[InitializeOnLoad]
public static class OnnxPolicyEditor
{
    static OnnxPolicyEditor()
    {
        OnnxPolicy.ImportOnnx = Import;
    }

    public static void Bind()
    {
        var path = OnnxPolicy.FindFile();
        if (string.IsNullOrEmpty(path))
        {
            Debug.LogError("[OnnxPolicy] No policy.onnx or policy.sentis in StreamingAssets or beside the player.");
            EditorApplication.Exit(2);
            return;
        }

        try
        {
            using var policy = OnnxPolicy.Open(path);
            var actions = policy.Evaluate(new float[OnnxPolicy.ObsDim]);
            Debug.Log($"[OnnxPolicy] bound {policy.Path} input {policy.InputName} [{string.Join("x", policy.InputShape)}] -> output {policy.OutputName} [{string.Join("x", policy.OutputShape)}] zero-obs actions {actions[0]}, {actions[1]}");
            EditorApplication.Exit(0);
        }
        catch (System.Exception e)
        {
            Debug.LogError("[OnnxPolicy] " + e);
            EditorApplication.Exit(1);
        }
    }

    public static Model ImportFile(string fullPath) => Import(fullPath);

    static Model Import(string fullPath)
    {
        // ONNXModelConverter is the editor importer's converter. StreamingAssets
        // keeps the .onnx as a raw file (DefaultImporter), so call it on the path.
        var asm = Assembly.Load("Unity.InferenceEngine.Editor");
        var type = asm.GetType("Unity.InferenceEngine.Editor.Onnx.ONNXModelConverter");
        if (type == null)
            throw new InvalidOperationException("Sentis ONNX converter is not in this editor.");
        var converter = Activator.CreateInstance(type, fullPath);
        var convert = type.GetMethod("Convert");
        return (Model)convert.Invoke(converter, null);
    }
}
