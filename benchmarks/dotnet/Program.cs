using System.Diagnostics;
using System.Runtime.Loader;
using System.Security.Cryptography;
using System.Text.Json;
using System.Text.Json.Serialization;
using DWSIM.Automation;
using DWSIM.Interfaces;
using DWSIM.Interfaces.Enums.GraphicObjects;
using DWSIM.Thermodynamics.PropertyPackages;
using DWSIM.Thermodynamics.Streams;
using DWSIM.UnitOperations.UnitOperations;
using DWSIM.UnitOperations.SpecialOps;

var output = Console.Out;
Console.SetOut(Console.Error);
var home = Environment.GetEnvironmentVariable("DWSIM_HOME")!;
AssemblyLoadContext.Default.Resolving += (context, name) =>
{
    var path = Path.Combine(home, name.Name + ".dll");
    return File.Exists(path) ? context.LoadFromAssemblyPath(path) : null;
};
Worker.Run(output, args);

static class Worker
{
    static readonly JsonSerializerOptions Json = new() {
        NumberHandling = JsonNumberHandling.AllowNamedFloatingPointLiterals
    };
    static string Version => typeof(Automation3).Assembly.GetName().Version!.ToString();

    public static void Run(TextWriter output, string[] args)
    {
        var automation = new Automation3();
        try
        {
            if (args is ["--reference", var path])
            {
                var digest = Convert.ToHexStringLower(SHA256.HashData(File.ReadAllBytes(path)));
                var live = new Model(automation.LoadFlowsheet2(path));
                live.Calculate(automation);
                var streams = live.Streams();
                var duties = live.Duties().ToArray();
                if (live.Diagnostics.Count != 0)
                    throw new InvalidDataException(string.Join(", ", live.Diagnostics));
                output.WriteLine(JsonSerializer.Serialize(new {
                    version = 1, source_sha256 = digest, engine_version = Version,
                    streams, duties
                }, Json));
                return;
            }

            Model? model = null;
            while (Console.ReadLine() is string line)
            {
                string op = "probe";
                try
                {
                    using var doc = JsonDocument.Parse(line);
                    var request = doc.RootElement;
                    var operation = request.GetProperty("op").GetString();
                    if (operation is not ("probe" or "prepare" or "solve" or "close"))
                        throw new InvalidDataException("Unknown operation");
                    op = operation;
                    if (op == "prepare") model = null;
                    bool force = request.TryGetProperty("force", out var f) && f.GetBoolean();
                    bool hasCase = request.TryGetProperty("case", out var input) && input.ValueKind != JsonValueKind.Null;
                    if ((request.TryGetProperty("version", out var v) && v.GetInt32() != 1) ||
                        (op == "prepare") != hasCase || (force && op != "solve"))
                        throw new InvalidDataException("Invalid v1 request");
                    object reply;
                    switch (op)
                    {
                        case "probe":
                            reply = new { version = 1, op, status = "ok", engine_version = Version,
                                capabilities = new { cases = new[] { "flash", "loop", "column", "mixer-flash" } },
                                optimization = new { capability = "native", evidence = "DWSIM flowsheet Optimization Cases", tested = false } };
                            break;
                        case "prepare":
                            model = new Model(automation.CreateFlowsheet(), input.Clone());
                            reply = new { version = 1, op, status = "ok", basis = model.Basis,
                                capabilities = model.Settings(), spec_echo = input.GetProperty("specs") };
                            break;
                        case "solve":
                            if (model == null) throw new InvalidOperationException("Prepare a case before solve");
                            // A new graph drops all cached output, tear and column state before timing.
                            if (force) model = new Model(automation.CreateFlowsheet(), model.Input);
                            reply = model.Solve(automation, args is ["--refine"]);
                            break;
                        case "close":
                            reply = new { version = 1, op, status = "ok" };
                            break;
                        default: throw new NotSupportedException("Unknown operation");
                    }
                    output.WriteLine(JsonSerializer.Serialize(reply, Json));
                    if (op == "close") break;
                }
                catch (Exception ex)
                {
                    Console.Error.WriteLine(ex);
                    output.WriteLine(JsonSerializer.Serialize(new { version = 1, op,
                        status = ex is NotSupportedException ? "unsupported" : "failed", reason = ex.Message }));
                }
            }
        }
        finally { automation.ReleaseResources(); }
    }
}

sealed class Model(IFlowsheet sheet)
{
    public JsonElement Input { get; }
    string Id => Input.GetProperty("id").GetString()!;
    JsonElement Specs => Input.GetProperty("specs");
    double Spec(string key) => Specs.GetProperty(key).GetDouble();
    string Thermo => Input.GetProperty("thermo").GetString()!;
    bool Live => Input.ValueKind == JsonValueKind.Undefined;
    public object Basis => new { thermo = Thermo, kij = Input.GetProperty("kij"),
        package = sheet.PropertyPackages.Values.Single().GetType().Name };
    IEnumerable<MaterialStream> Materials => sheet.SimulationObjects.Values.OfType<MaterialStream>();
    string Key(ISimulationObject obj) => Live ? obj.Name : obj.GraphicObject.Tag;
    DistillationColumn? column;
    public List<string> Diagnostics { get; } = [];

    ISimulationObject Add(ObjectType type, string tag) => sheet.AddObject(type, 100 * sheet.SimulationObjects.Count, 100, tag);
    MaterialStream Stream(string tag) => (MaterialStream)Add(ObjectType.MaterialStream, tag);

    public Model(IFlowsheet sheet, JsonElement input) : this(sheet)
    {
        Input = input;
        var names = input.GetProperty("components").EnumerateObject().Select(pair =>
        {
            var name = pair.Value.GetString()!;
            var compound = sheet.AddCompound(char.ToUpperInvariant(name[0]) + name[1..]);
            if (compound.CAS_Number != pair.Name) throw new InvalidDataException("Unexpected CAS for " + name);
            return compound.Name;
        }).ToArray();
        if (Thermo != (Id is "flash" or "loop" ? "peng_robinson" : "ideal"))
            throw new NotSupportedException($"Unsupported property method for {Id}: {Thermo}");
        if (Thermo == "peng_robinson")
        {
            var pr = new PengRobinsonPropertyPackage();
            var interactions = pr.m_pr.InteractionParameters;
            foreach (var a in names)
            foreach (var b in names.Where(b => b != a))
            {
                if (!interactions.ContainsKey(a)) interactions[a] = new();
                interactions[a][b] = new() { kij = input.GetProperty("kij").GetDouble() };
                if (pr.RET_KIJ(a, b) != 0) throw new NotSupportedException("Expected zero PR interaction");
            }
            sheet.AddPropertyPackage(pr);
        }
        else sheet.AddPropertyPackage(new RaoultPropertyPackage());

        var feeds = input.GetProperty("feeds").EnumerateArray().Select(feed =>
        {
            var stream = Stream(feed.GetProperty("source_id").GetString()!);
            stream.SetTemperature(feed.GetProperty("temperature_K").GetDouble());
            stream.SetPressure(feed.GetProperty("pressure_Pa").GetDouble());
            stream.SetOverallMolarComposition(stream.Phases[0].Compounds.Values.Select(c =>
                feed.GetProperty("z").GetProperty(c.ConstantProperties.CAS_Number).GetDouble()).ToArray());
            stream.SetMolarFlow(feed.GetProperty("flow_mol_s").GetDouble());
            return stream;
        }).ToArray();

        switch (Id)
        {
            case "flash": Separate(Throttle(feeds[0], Spec("pressure_Pa"))); break;
            case "mixer-flash":
                var heater = (Heater)Add(ObjectType.Heater, "heater");
                heater.CalcMode = Heater.CalculationMode.OutletTemperature;
                heater.OutletTemperature = Spec("heater_temperature_K");
                heater.DeltaP = 0;
                heater.ConnectFeedMaterialStream(Mix(feeds[0], feeds[1]), 0);
                heater.ConnectFeedEnergyStream(Add(ObjectType.EnergyStream, "heat"), 1);
                var heated = Stream("heated");
                heater.ConnectProductMaterialStream(heated, 0);
                Separate(heated);
                break;
            case "loop": Loop(feeds[0]); break;
            case "column": ColumnCase(feeds[0]); break;
            default: throw new NotSupportedException(Id);
        }
    }

    MaterialStream Throttle(MaterialStream feed, double pressure)
    {
        var valve = (Valve)Add(ObjectType.Valve, "valve");
        valve.CalcMode = Valve.CalculationMode.OutletPressure;
        valve.OutletPressure = pressure;
        valve.ConnectFeedMaterialStream(feed, 0);
        var result = Stream(Id == "loop" ? "recycle" : "throttled");
        valve.ConnectProductMaterialStream(result, 0);
        return result;
    }

    MaterialStream Mix(MaterialStream a, MaterialStream b)
    {
        var mixer = (Mixer)Add(ObjectType.Mixer, "mixer");
        mixer.PressureCalculation = Mixer.PressureBehavior.Minimum;
        mixer.ConnectFeedMaterialStream(a, 0);
        mixer.ConnectFeedMaterialStream(b, 1);
        var result = Stream("mixed");
        mixer.ConnectProductMaterialStream(result, 0);
        return result;
    }

    void Separate(MaterialStream feed)
    {
        var vessel = (Vessel)Add(ObjectType.Vessel, "flash");
        vessel.OverrideP = vessel.OverrideT = false;
        vessel.ConnectFeedMaterialStream(feed, 0);
        vessel.ConnectProductMaterialStream(Stream("vapor"), 0);
        vessel.ConnectProductMaterialStream(Stream("liquid"), 1);
    }

    void Loop(MaterialStream feed)
    {
        var recycle = Stream("tear_out");
        var compressor = (Compressor)Add(ObjectType.Compressor, "compressor");
        compressor.CalcMode = Compressor.CalculationMode.OutletPressure;
        compressor.ProcessPath = Compressor.ProcessPathType.Adiabatic;
        compressor.POut = Spec("compressor_pressure_Pa");
        compressor.AdiabaticEfficiency = 100 * Spec("isentropic_efficiency");
        compressor.ConnectFeedMaterialStream(Mix(feed, recycle), 0);
        compressor.ConnectFeedEnergyStream(Add(ObjectType.EnergyStream, "power"), 1);
        var compressed = Stream("compressed");
        compressor.ConnectProductMaterialStream(compressed, 0);

        var cooler = (Cooler)Add(ObjectType.Cooler, "cooler");
        cooler.CalcMode = Cooler.CalculationMode.OutletTemperature;
        cooler.OutletTemperature = Spec("cooler_temperature_K");
        cooler.DeltaP = 0;
        cooler.ConnectFeedMaterialStream(compressed, 0);
        var cooled = Stream("cooled");
        cooler.ConnectProductMaterialStream(cooled, 0);
        var splitter = (Splitter)Add(ObjectType.Splitter, "splitter");
        splitter.ConnectFeedMaterialStream(cooled, 0);
        splitter.OperationMode = Splitter.OpMode.SplitRatios;
        splitter.Ratios[0] = Spec("product_fraction");
        splitter.Ratios[1] = Spec("recycle_fraction");
        splitter.ConnectProductMaterialStream(Stream("product"), 0);
        var branch = Stream("split");
        splitter.ConnectProductMaterialStream(branch, 1);
        var tear = (Recycle)Add(ObjectType.OT_Recycle, "tear");
        tear.ConnectFeedMaterialStream(Throttle(branch, Spec("throttle_pressure_Pa")), 0);
        tear.ConnectProductMaterialStream(recycle, 0);
    }

    void ColumnCase(MaterialStream feed)
    {
        column = (DistillationColumn)Add(ObjectType.DistillationColumn, "column");
        column.SetNumberOfStages((int)Spec("positions"));
        column.CondenserType = Column.condtype.Total_Condenser;
        column.TotalCondenserSubcoolingDeltaT = 0;
        column.ColumnPressureDrop = column.CondenserDeltaP = 0;
        column.SetTopPressure(Spec("pressure_Pa"));
        column.ConnectFeed(feed, (int)Spec("feed_position") - 1);
        column.ConnectDistillate(Stream("distillate"));
        column.ConnectBottoms(Stream("bottoms"));
        column.ConnectCondenserDuty(Add(ObjectType.EnergyStream, "condenser_heat"));
        column.ConnectReboilerDuty(Add(ObjectType.EnergyStream, "reboiler_heat"));
        column.SetCondenserSpec("Stream_Ratio", Spec("reflux_ratio"), "");
        column.SetReboilerSpec("Stream_Ratio", Spec("boilup_ratio"), "");
    }

    public long Calculate(Automation3 automation)
    {
        Diagnostics.Clear();
        long start = Stopwatch.GetTimestamp();
        var errors = automation.CalculateFlowsheet4(sheet);
        long elapsed = Stopwatch.GetElapsedTime(start).Ticks * 100;
        foreach (var error in errors) Diagnostics.Add(error.ToString());
        if (!sheet.Solved) Diagnostics.Add("Flowsheet unsolved " + sheet.ErrorMessage);
        return elapsed;
    }

    static bool Finite(double? x) => x.HasValue && double.IsFinite(x.Value);
    static bool Positive(double? x) => x > 0 && Finite(x);
    static bool Fraction(double? x) => x is >= 0 and <= 1;

    public object[] Streams() => Materials.Select(m =>
    {
        var p = m.Phases[0].Properties;
        var g = m.GraphicObject;
        var role = !g.InputConnectors[0].IsAttached ? "feed" :
            !g.OutputConnectors[0].IsAttached ? "product" : "internal";
        var vf = m.Phases[2].Properties.molarfraction;
        var origins = new Dictionary<string, string>();
        if (vf == null && m.Phases[1].Properties.molarfraction == 1 &&
            m.Phases[7].Properties.molarfraction is null or 0)
        {
            vf = 0;
            origins["vapor_fraction"] = "derived: OverallLiquid = 1";
        }
        var z = m.Phases[0].Compounds.Values.ToDictionary(c => c.ConstantProperties.CAS_Number, c => c.MoleFraction);
        var enthalpy = p.enthalpy * p.massflow * 1000;
        if (!Positive(p.molarflow) || !Positive(p.massflow))
            Diagnostics.Add($"Expected positive flow in {Key(m)}, got {p.molarflow} mol/s, {p.massflow} kg/s");
        if (!m.Calculated || !Positive(p.temperature) || !Positive(p.pressure) || !Finite(enthalpy) ||
            !Fraction(vf) || z.Count == 0 || !z.Values.All(x => Fraction(x)))
            Diagnostics.Add($"Uncalculated or nonphysical stream {Key(m)}");
        return new {
            source_id = Key(m), tag = g.Tag, role, calculated = m.Calculated,
            basis = Live ? m.PropertyPackage.GetType().Name : Thermo,
            flow_mol_s = p.molarflow, flow_kg_s = p.massflow, temperature_K = p.temperature,
            pressure_Pa = p.pressure, enthalpy_flow_W = enthalpy,
            vapor_fraction = vf, origins, z
        };
    }).ToArray();

    object Duty(string id, string kind, double? watts)
    {
        if (!Finite(watts)) Diagnostics.Add($"Missing or nonfinite duty {id}");
        return new { source_id = id, kind, value_W = watts };
    }

    public IEnumerable<object> Duties()
    {
        if (!Live && Id == "flash")
            yield return new { source_id = "flash", kind = "heat", value_W = 0, origin = "specified" };
        if (!Live && Id == "mixer-flash")
        {
            yield return new { source_id = "mixer", kind = "heat", value_W = 0, origin = "specified" };
            yield return new { source_id = "separator", kind = "heat", value_W = 0, origin = "specified" };
        }
        foreach (var obj in sheet.SimulationObjects.Values)
        {
            switch (obj)
            {
                case Heater h: yield return Duty(Key(h), "heat", 1000 * h.DeltaQ); break;
                case Cooler c: yield return Duty(Key(c), "heat", -1000 * c.DeltaQ); break;
                case Compressor k: yield return Duty(Key(k), "work", 1000 * k.DeltaQ); break;
                case DistillationColumn d:
                    // DWSIM reports condenser removal positive and reboiler input negative.
                    yield return Duty(Live ? $"{Key(d)}:C" : "condenser", "heat", -1000 * d.CondenserDuty);
                    yield return Duty(Live ? $"{Key(d)}:R" : "reboiler", "heat", -1000 * d.ReboilerDuty);
                    break;
            }
        }
    }

    IEnumerable<object> Stages()
    {
        if (column == null) yield break;
        var cas = sheet.SelectedCompounds.Values.Select(c => c.CAS_Number).ToArray();
        for (int i = 0; i < column.NumberOfStages; i++)
        {
            var x = cas.Zip((double[])column.xf[i]!).ToDictionary();
            var y = cas.Zip((double[])column.yf[i]!).ToDictionary();
            if (!Positive(column.Tf[i]) || !Positive(column.Lf[i]) ||
                !Finite(column.Vf[i]) || column.Vf[i] < 0 ||
                x.Count != cas.Length || y.Count != cas.Length ||
                !x.Values.Concat(y.Values).All(v => Fraction(v)))
                Diagnostics.Add($"Nonphysical column position {i + 1}");
            yield return new {
                position = i + 1, temperature_K = column.Tf[i],
                liquid_mol_s = column.Lf[i], vapor_mol_s = column.Vf[i], x, y
            };
        }
    }

    public object Settings()
    {
        var pp = (PropertyPackage)sheet.PropertyPackages.Values.Single();
        var tear = sheet.SimulationObjects.Values.OfType<Recycle>().SingleOrDefault()?.ConvergenceParameters;
        return new {
            solver = "Automation3.CalculateFlowsheet4",
            flash = pp.FlashSettings.Where(p => p.Key.ToString().EndsWith("_Loop_Tolerance"))
                .ToDictionary(p => p.Key.ToString(), p => p.Value),
            column_internal = column?.InternalLoopTolerance, column_external = column?.ExternalLoopTolerance,
            recycle_mass = tear?.VazaoMassica, recycle_relative_mass = tear?.VazaoMassicaRelativa,
            recycle_temperature = tear?.Temperatura
        };
    }

    // Separate verification run only. Never change the timed cases or live imports.
    void Refine()
    {
        var package = (PropertyPackage)sheet.PropertyPackages.Values.Single();
        foreach (var key in package.FlashSettings.Keys.Where(k => k.ToString().EndsWith("_Loop_Tolerance")))
            package.FlashSettings[key] = "1E-08";
        if (column != null) column.InternalLoopTolerance = column.ExternalLoopTolerance = 1e-8;
        foreach (var tear in sheet.SimulationObjects.Values.OfType<Recycle>())
        {
            tear.ConvergenceParameters.VazaoMassica = 1e-9;
            tear.ConvergenceParameters.VazaoMassicaRelativa = 1e-9;
            tear.ConvergenceParameters.Temperatura = 1e-7;
        }
    }

    object Properties()
    {
        var feed = Materials.First(m => !m.GraphicObject.InputConnectors[0].IsAttached);
        var pp = (PropertyPackage)feed.PropertyPackage;
        pp.CurrentMaterialStream = feed;
        var compounds = feed.Phases[0].Compounds.Values.Select(c => c.ConstantProperties).ToArray();
        var mw = compounds.Select(c => c.Molar_Weight).ToArray();
        double[] z = Id == "loop" ? [0.8, 0.2] : [0.5, 0.5];
        double H(double t, double p, State phase) =>
            pp.DW_CalcEnthalpy(z, t, p, phase) * z.Zip(mw, (x, m) => x * m).Sum();
        if (Id == "loop")
            return new { MW_g_mol = mw, delta_h_J_mol = H(360, 202650, State.Vapor) - H(300, 101325, State.Vapor) };
        var liquid = pp.DW_CalcFugCoeff(z, 368, 101325, State.Liquid);
        var vapor = pp.DW_CalcFugCoeff(z, 368, 101325, State.Vapor);
        return new {
            MW_g_mol = mw,
            K = liquid.Zip(vapor, (l, v) => l / v),
            stage_Psat_Pa = column == null ? null : Enumerable.Range(0, column.NumberOfStages)
                .Select(i => compounds.Select(c => pp.AUX_PVAPi(c, column.Tf[i])).ToArray()).ToArray(),
            Psat_Pa = new[] {355, 368, 377}.Select(t => compounds.Select(c => pp.AUX_PVAPi(c, t)).ToArray()).ToArray(),
            liquid_rise_J_mol = Id == "flash" ? H(380, 202650, State.Liquid) - H(365, 101325, State.Liquid) :
                H(340, 101325, State.Liquid) - H(300, 101325, State.Liquid),
            delta_h_J_mol = H(368, 101325, State.Vapor) - H(368, 101325, State.Liquid)
        };
    }

    public object Solve(Automation3 automation, bool refine)
    {
        if (refine) Refine();
        // Verify actual state transition on the newly built product streams.
        var products = Materials.Where(m => !m.GraphicObject.OutputConnectors[0].IsAttached).ToArray();
        bool fresh = products.Length > 0 && products.All(m => !m.Calculated);
        long elapsed = Calculate(automation);
        bool recalculated = fresh && products.All(m => m.Calculated);
        var streams = Streams();
        var duties = Duties().ToArray();
        var stages = Stages().ToArray();
        var residuals = new Dictionary<string, object>();
        if (refine)
        {
            residuals["properties"] = Properties();
            residuals["settings"] = Settings();
        }
        double Flow(string tag) => Materials.Single(m => Key(m) == tag).GetMolarFlow();
        if (column != null)
        {
            residuals["L/D"] = column.Lf[0] / Flow("distillate");
            residuals["V/B"] = column.Vf[^1] / Flow("bottoms");
        }
        return new { version = 1, op = "solve", status = Diagnostics.Count == 0 ? "solved" : "failed",
            reason = string.Join(", ", Diagnostics), diagnostics = Diagnostics, elapsed_ns = elapsed,
            recalculated, streams, duties, stages, residuals };
    }
}
