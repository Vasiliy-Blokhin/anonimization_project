using System;
using System.Collections.Generic;
using System.Threading.Tasks;

namespace NppDcs;

public class D33UnitState
{
    public int d31Id { get; set; }
    public string D34Name { get; set; } = "";
    public double ThermalPowerMwt { get; set; }
    public double CoolantPressureMpa { get; set; }
    public double D35OutletTemperatureC { get; set; }
}

public class ProtectionSignal
{
    public int d31Id { get; set; }
    public string SignalCode { get; set; } = "";
    public string Description { get; set; } = "";
    public bool Active { get; set; }
}

public class D30OpsService
{
    private readonly List<D33UnitState> _d36 = new()
    {
        new D33UnitState { d31Id = 1, D34Name = "Блок №1 ВВЭР-1000", ThermalPowerMwt = 3000.0, CoolantPressureMpa = 15.7 },
        new D33UnitState { d31Id = 2, D34Name = "Блок №2 ВВЭР-1000", ThermalPowerMwt = 3000.0, CoolantPressureMpa = 15.7 },
    };

    public Task<D33UnitState?> GetD32OverviewAsync(int d31Id)
    {
        var unit = _d36.Find(r => r.d31Id == d31Id);
        return Task.FromResult(unit);
    }

    public Task<List<ProtectionSignal>> GetProtectionSignalsAsync(int d31Id)
    {
        var signals = new List<ProtectionSignal>
        {
            new() { d31Id = d31Id, SignalCode = "AZ-1", Description = "Превышение мощности реактора", Active = false },
            new() { d31Id = d31Id, SignalCode = "AZ-2", Description = "Разгерметизация первого контура", Active = false },
            new() { d31Id = d31Id, SignalCode = "RZ-3", Description = "Снижение давления в питательной воде", Active = false },
        };
        return Task.FromResult(signals);
    }

    public Task<int> TriggerEmergencyProtectionAsync(int d31Id)
    {
        // Условное число стержней СУЗ, опустившихся при срабатывании АЗ
        Console.WriteLine($"Срабатывание АЗ на блоке {d31Id}");
        return Task.FromResult(163);
    }
}
