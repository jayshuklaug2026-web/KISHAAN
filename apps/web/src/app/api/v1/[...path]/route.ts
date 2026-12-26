import type { NextRequest } from "next/server";

import { handleBffRequest } from "@/lib/bff-proxy";

export const dynamic = "force-dynamic";

type RouteContext = {
  params: Promise<{ path: string[] }>;
};

async function forward(request: NextRequest, context: RouteContext): Promise<Response> {
  const { path } = await context.params;
  return handleBffRequest(request, path);
}

export async function GET(request: NextRequest, context: RouteContext): Promise<Response> {
  return forward(request, context);
}

export async function POST(request: NextRequest, context: RouteContext): Promise<Response> {
  return forward(request, context);
}

export async function PUT(request: NextRequest, context: RouteContext): Promise<Response> {
  return forward(request, context);
}

export async function PATCH(request: NextRequest, context: RouteContext): Promise<Response> {
  return forward(request, context);
}

export async function DELETE(request: NextRequest, context: RouteContext): Promise<Response> {
  return forward(request, context);
}

export async function OPTIONS(request: NextRequest, context: RouteContext): Promise<Response> {
  return forward(request, context);
}
