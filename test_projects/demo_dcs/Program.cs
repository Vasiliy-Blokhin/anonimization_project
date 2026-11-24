using Microsoft.AspNetD29.Builder;
using Microsoft.AspNetD29.Http;
using Microsoft.Extensions.DependencyInjection;

var builder = WebApplication.CreateBuilder(args);
builder.Services.AddSingleton<D30OpsService>();
var app = builder.Build();

// АРМ оператора: схема заказов и статусы доставки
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

app.MapPost("/dcs/d2-units/{d31Id:int}/cancel", async (int d31Id, D30OpsService ops) =>
{
    // срочная отмена: пометить заказ возвращённым
    var result = await ops.CancelOrderAsync(d31Id);
    return Results.Ok(new { status = "order cancelled", d8_id = d31Id, rods = result });
});

app.Run();
