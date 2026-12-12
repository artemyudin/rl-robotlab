using System;
using System.IO;
using Unity.InferenceEngine;
using UnityEngine;

/// <summary>
/// Loads a JetRacer policy and binds it by shape: one float input whose last
/// dimension is 31, one float output whose last dimension is 2.
///
/// Search order: StreamingAssets, then the folder beside the player
/// (<c>Application.dataPath/..</c>, which is the exe directory in a build).
/// A <c>.sentis</c> file loads in the player. A raw <c>.onnx</c> loads in the
/// editor, where <see cref="ImportOnnx"/> is set.
/// </summary>
public sealed class OnnxPolicy : IDisposable
{
    public const int ObsDim = 31;
    public const int ActDim = 2;

    /// <summary>Editor-only ONNX import. Null in a player build.</summary>
    public static Func<string, Model> ImportOnnx;

    public string Path { get; }
    public string InputName { get; }
    public string OutputName { get; }
    public int[] InputShape { get; }
    public int[] OutputShape { get; }

    readonly Worker _worker;
    readonly int _inputIndex;

    OnnxPolicy(string path, Model model, Worker worker, int inputIndex, string inputName, string outputName, int[] inputShape, int[] outputShape)
    {
        Path = path;
        _worker = worker;
        _inputIndex = inputIndex;
        InputName = inputName;
        OutputName = outputName;
        InputShape = inputShape;
        OutputShape = outputShape;
    }

    public static string FindFile()
    {
        var streaming = Application.streamingAssetsPath;
        var beside = System.IO.Path.GetFullPath(System.IO.Path.Combine(Application.dataPath, ".."));
        // The player cannot import raw ONNX. Prefer the serialized graph there,
        // and the .onnx in the editor (where ImportOnnx is set).
        string[] names = ImportOnnx == null
            ? new[] { "policy.sentis", "policy.onnx" }
            : new[] { "policy.onnx", "policy.sentis" };
        string[] dirs = { streaming, beside };
        foreach (var dir in dirs)
        foreach (var name in names)
        {
            var path = System.IO.Path.Combine(dir, name);
            if (File.Exists(path)) return path;
        }
        return null;
    }

    public static OnnxPolicy Open(string path = null)
    {
        path ??= FindFile();
        if (string.IsNullOrEmpty(path) || !File.Exists(path))
            throw new FileNotFoundException("No policy.onnx or policy.sentis in StreamingAssets or beside the player.");

        var model = LoadModel(path);
        var input = BindInput(model);
        var worker = new Worker(model, BackendType.CPU);
        var (outputName, outputShape) = BindOutput(worker, model, input.index);
        return new OnnxPolicy(path, model, worker, input.index, input.name, outputName, ShapeOf(input.shape), outputShape);
    }

    public float[] Evaluate(float[] observation)
    {
        if (observation == null || observation.Length != ObsDim)
            throw new ArgumentException($"observation must be {ObsDim} floats, got {observation?.Length ?? 0}.");
        using var input = new Tensor<float>(new TensorShape(1, ObsDim), observation);
        _worker.SetInput(_inputIndex, input);
        _worker.Schedule();
        using var output = _worker.PeekOutput(OutputName) as Tensor<float>;
        if (output == null)
            throw new InvalidOperationException($"output '{OutputName}' is not a float tensor.");
        var values = output.DownloadToArray();
        if (values.Length != ActDim)
            throw new InvalidOperationException($"output '{OutputName}' has {values.Length} values, expected {ActDim}.");
        return values;
    }

    public void Dispose()
    {
        _worker?.Dispose();
    }

    static Model LoadModel(string path)
    {
        if (path.EndsWith(".onnx", StringComparison.OrdinalIgnoreCase))
        {
            if (ImportOnnx == null)
                throw new InvalidOperationException(
                    "A player build cannot import raw ONNX. Use policy.sentis beside the player, or load policy.onnx in the editor.");
            return ImportOnnx(path);
        }
        return ModelLoader.Load(path);
    }

    static Model.Input BindInput(Model model)
    {
        Model.Input? match = null;
        foreach (var input in model.inputs)
        {
            if (input.shape.isRankDynamic) continue;
            if (input.shape.Get(-1) != ObsDim) continue;
            match = input;
            break;
        }
        if (match == null)
            throw new InvalidOperationException($"No float input with last dimension {ObsDim}. Inputs: {Describe(model)}");
        return match.Value;
    }

    static (string name, int[] shape) BindOutput(Worker worker, Model model, int inputIndex)
    {
        using var probe = new Tensor<float>(new TensorShape(1, ObsDim));
        worker.SetInput(inputIndex, probe);
        worker.Schedule();
        foreach (var output in model.outputs)
        {
            if (worker.PeekOutput(output.name) is not Tensor<float> tensor) continue;
            if (tensor.shape.rank > 0 && tensor.shape[-1] == ActDim)
                return (output.name, ToArray(tensor.shape));
        }
        var fallback = worker.PeekOutput() as Tensor<float>;
        var got = fallback == null ? "none" : string.Join("x", ToArray(fallback.shape));
        throw new InvalidOperationException($"No float output with last dimension {ActDim}. Got {got}.");
    }

    static int[] ShapeOf(DynamicTensorShape shape)
    {
        if (shape.isRankDynamic) return Array.Empty<int>();
        var dims = new int[shape.rank];
        for (var i = 0; i < dims.Length; i++) dims[i] = shape.Get(i);
        return dims;
    }

    static int[] ToArray(TensorShape shape)
    {
        var dims = new int[shape.rank];
        for (var i = 0; i < dims.Length; i++) dims[i] = shape[i];
        return dims;
    }

    static string Describe(Model model)
    {
        if (model.inputs.Count == 0) return "(none)";
        var parts = new string[model.inputs.Count];
        for (var i = 0; i < model.inputs.Count; i++)
        {
            var input = model.inputs[i];
            var dims = input.shape.isRankDynamic ? "?" : string.Join("x", ShapeOf(input.shape));
            parts[i] = $"{input.name}[{dims}]";
        }
        return string.Join(", ", parts);
    }
}
