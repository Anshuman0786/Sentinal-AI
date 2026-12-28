'use strict';

// Orders API: a small Express service. Telemetry is set up in tracing.js;
// this file only uses the vendor-neutral OpenTelemetry API for one custom
// metric, and pino for logs (the pino instrumentation forwards log records
// and adds trace ids).

const { randomUUID } = require('node:crypto');
const express = require('express');
const pino = require('pino');
const { metrics } = require('@opentelemetry/api');

const PORT = Number(process.env.PORT || 8080);
// The stock lookup goes over HTTP to this same process, so every order
// produces a client span and a second server span in the same trace.
const STOCK_URL = process.env.STOCK_URL || `http://127.0.0.1:${PORT}`;

const logger = pino({ name: 'orders' });
const ordersCreated = metrics
  .getMeter('orders')
  .createCounter('orders_created_total', { description: 'Orders accepted, by SKU' });

const orders = new Map();
const stock = { widget: 100000, gadget: 100000, gizmo: 0 };

const app = express();
app.use(express.json());

app.get('/health', (_req, res) => {
  res.json({ status: 'ok' });
});

app.get('/stock/:sku', (req, res) => {
  const { sku } = req.params;
  if (!(sku in stock)) {
    return res.status(404).json({ detail: `unknown sku ${sku}` });
  }
  res.json({ sku, available: stock[sku] });
});

app.post('/orders', async (req, res) => {
  const sku = String(req.body?.sku ?? '');
  const quantity = Number(req.body?.quantity ?? 1);
  if (!sku || !Number.isInteger(quantity) || quantity < 1) {
    return res.status(422).json({ detail: 'sku and a positive integer quantity are required' });
  }

  const response = await fetch(`${STOCK_URL}/stock/${encodeURIComponent(sku)}`);
  if (response.status === 404) {
    return res.status(404).json({ detail: `unknown sku ${sku}` });
  }
  if (!response.ok) {
    throw new Error(`stock lookup failed with HTTP ${response.status}`);
  }

  const { available } = await response.json();
  if (available < quantity) {
    logger.warn({ sku, quantity }, 'Order rejected: insufficient stock');
    return res.status(409).json({ detail: 'insufficient stock' });
  }

  stock[sku] -= quantity;
  const order = { id: randomUUID().slice(0, 12), sku, quantity };
  orders.set(order.id, order);
  ordersCreated.add(1, { sku });
  logger.info({ order_id: order.id, sku, quantity }, 'Order created');
  res.status(201).json(order);
});

app.get('/orders/:id', (req, res) => {
  const order = orders.get(req.params.id);
  if (!order) {
    return res.status(404).json({ detail: 'order not found' });
  }
  res.json(order);
});

// Always throws, to produce an error span and an error log on purpose.
app.get('/fail', () => {
  throw new Error('PaymentGatewayError: upstream declined request');
});

app.use((err, req, res, _next) => {
  logger.error({ err, path: req.path }, err.message);
  res.status(500).json({ detail: 'internal server error' });
});

app.listen(PORT, () => {
  logger.info({ port: PORT }, 'Orders API listening');
});
