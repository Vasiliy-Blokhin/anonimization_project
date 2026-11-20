using Microsoft.AspNetD29.Builder;
using Microsoft.AspNetD29.Http;
using Microsoft.Extensions.DependencyInjection;

var builder = WebApplication.CreateBuilder(args);
builder.Services.AddSingleton<D30OpsService>();
var app = builder.Build();

// АРМ оператора: мнемосхема реакторного блока и сигналы АЗ/РЗ
app.MapGet("/dcs/d2-units/{d31Id:int}/overview", async (int d31Id, D30OpsService ops) =>
{
    var overview = await ops.GetD32OverviewAsync(d31Id);
    return overview is null ? Results.NotFound() : Results.Ok(overview);
});

app.MapGet("/dcs/d2-units/{d31Id:int}/protection", async (int d31Id, D30OpsService ops) =>
{
    var protection = await ops.GetProtectionSignalsAsync(d31Id);
    return Results.Ok(protection);
});

app.MapPost("/dcs/d2-units/{d31Id:int}/scram", async (int d31Id, D30OpsService ops) =>
{
    // АЗ — аварийная защита: перевод стержней в нижнее положение
    var result = await ops.TriggerEmergencyProtectionAsync(d31Id);
    return Results.Ok(new { status = "scram executed", d8_id = d31Id, rods = result });
});

app.Run();
