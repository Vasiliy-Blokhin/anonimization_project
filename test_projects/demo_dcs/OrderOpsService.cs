using System;
using System.Collections.Generic;
using System.Threading.Tasks;

namespace ShopDcs;

public class D33UnitState
{
    public int d31Id { get; set; }
    public string D34Name { get; set; } = "";
    public double OrderAmount { get; set; }
    public double DeliveryWeightKg { get; set; }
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
        new D33UnitState { d31Id = 1, D34Name = "Заказ №1001", OrderAmount = 3000.0, DeliveryWeightKg = 15.7 },
        new D33UnitState { d31Id = 2, D34Name = "Заказ №1002", OrderAmount = 3000.0, DeliveryWeightKg = 15.7 },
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
            new() { d31Id = d31Id, SignalCode = "SIG-1", Description = "Превышение суммы заказа", Active = false },
            new() { d31Id = d31Id, SignalCode = "SIG-2", Description = "Задержка доставки", Active = false },
            new() { d31Id = d31Id, SignalCode = "SIG-3", Description = "Нет ответа от склада", Active = false },
        };
        return Task.FromResult(signals);
    }

    public Task<int> CancelOrderAsync(int d31Id)
    {
        // Условное число позиций, отменённых при срабатывании
        Console.WriteLine($"Отмена заказа {d31Id}");
        return Task.FromResult(163);
    }
}
